"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import settings
from app.routes import events, health, ingest, webhooks


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        from arq import create_pool
        from arq.connections import RedisSettings

        app.state.arq_pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    except Exception:
        app.state.arq_pool = None
    try:
        yield
    finally:
        pool = getattr(app.state, "arq_pool", None)
        if pool is not None:
            await pool.aclose()


app = FastAPI(title="Webhook Relay", version="0.1.0", lifespan=lifespan)

app.include_router(health.router)
app.include_router(webhooks.router)
app.include_router(events.router)
app.include_router(ingest.router)
