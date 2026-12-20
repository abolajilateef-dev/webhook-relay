"""Admin endpoint: paginated delivery log for a webhook."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import Event
from app.schemas import EventOut
from app.security import require_admin_token

router = APIRouter(prefix="/webhooks", tags=["events"], dependencies=[Depends(require_admin_token)])


@router.get("/{webhook_id}/events", response_model=list[EventOut])
async def list_events(
    webhook_id: int,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> list[Event]:
    stmt = select(Event).where(Event.webhook_id == webhook_id)
    if status_filter:
        stmt = stmt.where(Event.status == status_filter)
    stmt = stmt.order_by(Event.id.desc()).limit(limit)
    result = await session.execute(stmt)
    return list(result.scalars().all())
