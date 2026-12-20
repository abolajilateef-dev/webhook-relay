"""arq worker: forwards persisted events with retry + backoff."""

from datetime import datetime, timezone

import httpx
from arq import Retry
from arq.connections import RedisSettings
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.db import AsyncSessionLocal
from app.models import Event

MAX_TRIES = 5


def _backoff(job_try: int) -> int:
    return min(2 ** (job_try - 1) * 2, 32)


async def forward_event(ctx, event_row_id: int) -> None:
    client: httpx.AsyncClient = ctx["http"]
    job_try = ctx.get("job_try", 1)

    async with AsyncSessionLocal() as s:
        result = await s.execute(
            select(Event).options(selectinload(Event.webhook)).where(Event.id == event_row_id)
        )
        event = result.scalar_one_or_none()
        if event is None or event.status == "delivered":
            return

        destination = event.webhook.destination_url
        payload = event.payload
        delivery_id = event.event_id

        try:
            response = await client.post(
                destination,
                content=payload,
                headers={
                    "Content-Type": "application/json",
                    "X-Relay-Event-Id": delivery_id,
                },
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            event.attempts += 1
            event.last_error = f"network: {type(exc).__name__}: {exc}"
            if job_try >= MAX_TRIES:
                event.status = "failed"
                await s.commit()
                return
            await s.commit()
            raise Retry(defer=_backoff(job_try))

        event.attempts += 1
        code = response.status_code
        if 200 <= code < 300:
            event.status = "delivered"
            event.delivered_at = datetime.now(timezone.utc)
            event.last_error = None
            await s.commit()
            return

        event.last_error = f"HTTP {code}"
        if code == 429 or code >= 500:
            if job_try >= MAX_TRIES:
                event.status = "failed"
                await s.commit()
                return
            await s.commit()
            raise Retry(defer=_backoff(job_try))

        event.status = "failed"
        await s.commit()


async def startup(ctx) -> None:
    ctx["http"] = httpx.AsyncClient(timeout=10)


async def shutdown(ctx) -> None:
    await ctx["http"].aclose()


class WorkerSettings:
    functions = [forward_event]
    on_startup = startup
    on_shutdown = shutdown
    max_tries = MAX_TRIES
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
