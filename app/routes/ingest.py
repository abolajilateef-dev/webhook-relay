"""Public ingest endpoint: HMAC-auth'd event intake, filter, dedup, enqueue."""

import hashlib

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import AsyncSessionLocal, get_session
from app.models import Event, Webhook
from app.security import verify_hmac_sha256

router = APIRouter(tags=["ingest"])


async def _enqueue(request: Request, event_row_id: int) -> None:
    pool = getattr(request.app.state, "arq_pool", None)
    if pool is None:
        return
    await pool.enqueue_job("forward_event", event_row_id)


@router.post("/ingest/{api_key}")
async def ingest(
    api_key: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict:
    result = await session.execute(
        select(Webhook).where(Webhook.api_key == api_key, Webhook.active.is_(True))
    )
    webhook = result.scalar_one_or_none()
    if not webhook:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="unknown api_key")

    body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")
    if not verify_hmac_sha256(webhook.secret, body, signature):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="bad signature")

    event_id = request.headers.get("X-GitHub-Delivery") or hashlib.sha256(body).hexdigest()

    header_match = request.headers.get(webhook.header_name) == webhook.header_value
    type_match = request.headers.get("X-GitHub-Event") == webhook.event_type
    filtered = not (header_match and type_match)

    new_event = Event(
        webhook_id=webhook.id,
        event_id=event_id,
        payload=body,
        status="filtered" if filtered else "pending",
    )
    new_row = False
    async with AsyncSessionLocal() as s2:
        s2.add(new_event)
        try:
            await s2.commit()
            row_id = new_event.id
            row_status = new_event.status
            new_row = True
        except IntegrityError:
            await s2.rollback()
            result = await s2.execute(
                select(Event.id, Event.status).where(
                    Event.webhook_id == webhook.id, Event.event_id == event_id
                )
            )
            row_id, row_status = result.one()

    if filtered:
        return {"status": "filtered", "event_id": event_id}

    if new_row or row_status == "pending":
        await _enqueue(request, row_id)

    return {"status": "accepted", "event_id": event_id}
