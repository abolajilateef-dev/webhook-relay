"""Ingest endpoint: happy path, auth, dedup, orphan recovery, filter, 404."""

import hashlib
import hmac

from sqlalchemy import func, select

from app.db import AsyncSessionLocal
from app.models import Event


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _headers(secret: str, body: bytes, event_id: str = "deliv-1", event_type: str = "push", source: str = "github") -> dict:
    return {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": _sign(secret, body),
        "X-GitHub-Delivery": event_id,
        "X-GitHub-Event": event_type,
        "X-Relay-Source": source,
    }


async def _count_events(webhook_id: int) -> int:
    async with AsyncSessionLocal() as s:
        r = await s.execute(select(func.count(Event.id)).where(Event.webhook_id == webhook_id))
        return r.scalar_one()


async def test_ingest_happy_path(async_client, sample_webhook):
    body = b'{"zen":"hi"}'
    r = await async_client.post(
        f"/ingest/{sample_webhook['api_key']}",
        content=body,
        headers=_headers(sample_webhook["secret"], body),
    )
    assert r.status_code == 200
    assert r.json() == {"status": "accepted", "event_id": "deliv-1"}
    assert await _count_events(sample_webhook["id"]) == 1
    assert async_client.fake_pool.jobs == [("forward_event", (1,))]


async def test_ingest_bad_signature(async_client, sample_webhook):
    body = b'{"zen":"hi"}'
    h = _headers("wrong-secret", body)
    r = await async_client.post(
        f"/ingest/{sample_webhook['api_key']}", content=body, headers=h
    )
    assert r.status_code == 401
    assert await _count_events(sample_webhook["id"]) == 0


async def test_ingest_dedup(async_client, sample_webhook):
    body = b'{"zen":"hi"}'
    h = _headers(sample_webhook["secret"], body)
    r1 = await async_client.post(f"/ingest/{sample_webhook['api_key']}", content=body, headers=h)
    r2 = await async_client.post(f"/ingest/{sample_webhook['api_key']}", content=body, headers=h)
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert await _count_events(sample_webhook["id"]) == 1


async def test_ingest_orphan_reenqueue(async_client, sample_webhook):
    body = b'{"zen":"hi"}'
    async with AsyncSessionLocal() as s:
        s.add(Event(webhook_id=sample_webhook["id"], event_id="deliv-1", payload=body, status="pending"))
        await s.commit()
    r = await async_client.post(
        f"/ingest/{sample_webhook['api_key']}",
        content=body,
        headers=_headers(sample_webhook["secret"], body),
    )
    assert r.status_code == 200
    assert await _count_events(sample_webhook["id"]) == 1
    assert len(async_client.fake_pool.jobs) == 1


async def test_ingest_filter_miss(async_client, sample_webhook):
    body = b'{"zen":"hi"}'
    h = _headers(sample_webhook["secret"], body, event_type="pull_request")
    r = await async_client.post(f"/ingest/{sample_webhook['api_key']}", content=body, headers=h)
    assert r.status_code == 200
    assert r.json()["status"] == "filtered"
    async with AsyncSessionLocal() as s:
        row = (await s.execute(select(Event))).scalar_one()
        assert row.status == "filtered"
    assert async_client.fake_pool.jobs == []


async def test_ingest_unknown_api_key(async_client):
    body = b'{"zen":"hi"}'
    r = await async_client.post(
        "/ingest/ak_does_not_exist", content=body, headers={"X-Hub-Signature-256": "sha256=0"}
    )
    assert r.status_code == 404
