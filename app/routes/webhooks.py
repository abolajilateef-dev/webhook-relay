"""Admin endpoints to create and read webhook configurations."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import Webhook
from app.schemas import WebhookCreate, WebhookOut, WebhookOutSafe
from app.security import generate_api_key, generate_secret, require_admin_token

router = APIRouter(prefix="/webhooks", tags=["webhooks"], dependencies=[Depends(require_admin_token)])


@router.post("", response_model=WebhookOut, status_code=status.HTTP_201_CREATED)
async def create_webhook(
    body: WebhookCreate,
    session: AsyncSession = Depends(get_session),
) -> WebhookOut:
    webhook = Webhook(
        api_key=generate_api_key(),
        secret=generate_secret(),
        destination_url=str(body.destination_url),
        header_name=body.header_name,
        header_value=body.header_value,
        event_type=body.event_type,
    )
    session.add(webhook)
    await session.commit()
    await session.refresh(webhook)
    return WebhookOut.model_validate(webhook)


@router.get("/{webhook_id}", response_model=WebhookOutSafe)
async def get_webhook(
    webhook_id: int,
    session: AsyncSession = Depends(get_session),
) -> WebhookOutSafe:
    result = await session.execute(select(Webhook).where(Webhook.id == webhook_id))
    webhook = result.scalar_one_or_none()
    if not webhook:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="webhook not found")
    return WebhookOutSafe.from_model(webhook)
