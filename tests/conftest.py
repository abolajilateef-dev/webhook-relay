"""Shared pytest fixtures: HTTP client, DB cleanup, and a seeded webhook."""

import asyncio

import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.config import settings
from app.db import AsyncSessionLocal
from app.main import app


class _FakePool:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple]] = []

    async def enqueue_job(self, name: str, *args) -> None:
        self.jobs.append((name, args))

    async def aclose(self) -> None:
        pass


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(autouse=True)
async def _truncate_tables():
    async with AsyncSessionLocal() as s:
        await s.execute(text("TRUNCATE events, webhooks RESTART IDENTITY CASCADE"))
        await s.commit()
    yield


@pytest_asyncio.fixture
async def async_client():
    fake_pool = _FakePool()
    async with LifespanManager(app):
        app.state.arq_pool = fake_pool
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            client.fake_pool = fake_pool
            yield client


@pytest_asyncio.fixture
async def sample_webhook(async_client):
    headers = {"Authorization": f"Bearer {settings.admin_token}"}
    r = await async_client.post(
        "/webhooks",
        json={
            "destination_url": "https://example.com/hook",
            "header_name": "X-Relay-Source",
            "header_value": "github",
            "event_type": "push",
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()
