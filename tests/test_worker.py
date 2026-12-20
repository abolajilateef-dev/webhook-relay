"""Worker forward: delivery, 5xx retry, 4xx fail, already-delivered skip."""

import pytest
import respx
from arq import Retry
from httpx import AsyncClient, MockTransport, Response
from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.models import Event, Webhook
from app.worker import forward_event


async def _seed() -> tuple[int, int, str]:
    async with AsyncSessionLocal() as s:
        w = Webhook(
            api_key="ak_test",
            secret="sk_test",
            destination_url="https://dest.example.com/hook",
            header_name="X-Relay-Source",
            header_value="github",
            event_type="push",
        )
        s.add(w)
        await s.commit()
        await s.refresh(w)
        e = Event(
            webhook_id=w.id,
            event_id="dlv-1",
            payload=b'{"x":1}',
            status="pending",
        )
        s.add(e)
        await s.commit()
        await s.refresh(e)
        return w.id, e.id, w.destination_url


async def _get_event(event_id: int) -> Event:
    async with AsyncSessionLocal() as s:
        return (await s.execute(select(Event).where(Event.id == event_id))).scalar_one()


async def test_worker_happy_forward():
    _, event_id, dest = await _seed()
    async with respx.mock(base_url=dest) as mock:
        mock.post("").mock(return_value=Response(200))
        async with AsyncClient() as http:
            await forward_event({"http": http, "job_try": 1}, event_id)
    e = await _get_event(event_id)
    assert e.status == "delivered"
    assert e.attempts == 1
    assert e.delivered_at is not None


async def test_worker_retries_on_5xx(_truncate_tables):
    _, event_id, dest = await _seed()
    async with respx.mock(base_url=dest) as mock:
        mock.post("").mock(return_value=Response(500))
        async with AsyncClient() as http:
            with pytest.raises(Retry):
                await forward_event({"http": http, "job_try": 1}, event_id)
    e = await _get_event(event_id)
    assert e.status == "pending"
    assert e.attempts == 1
    assert "500" in e.last_error


async def test_worker_fails_on_4xx(_truncate_tables):
    _, event_id, dest = await _seed()
    async with respx.mock(base_url=dest) as mock:
        mock.post("").mock(return_value=Response(400))
        async with AsyncClient() as http:
            await forward_event({"http": http, "job_try": 1}, event_id)
    e = await _get_event(event_id)
    assert e.status == "failed"
    assert e.attempts == 1
    assert "400" in e.last_error


async def test_worker_skip_already_delivered():
    _, event_id, dest = await _seed()
    async with AsyncSessionLocal() as s:
        e = (await s.execute(select(Event).where(Event.id == event_id))).scalar_one()
        e.status = "delivered"
        await s.commit()

    calls = {"n": 0}

    def handler(_req):
        calls["n"] += 1
        return Response(200)

    async with AsyncClient(transport=MockTransport(handler)) as http:
        await forward_event({"http": http, "job_try": 1}, event_id)
    assert calls["n"] == 0


async def test_worker_fails_after_max_tries():
    _, event_id, dest = await _seed()
    async with respx.mock(base_url=dest) as mock:
        mock.post("").mock(return_value=Response(503))
        async with AsyncClient() as http:
            await forward_event({"http": http, "job_try": 5}, event_id)
    e = await _get_event(event_id)
    assert e.status == "failed"
