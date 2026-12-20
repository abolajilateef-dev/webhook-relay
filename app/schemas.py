"""Pydantic request and response models."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, HttpUrl


class WebhookCreate(BaseModel):
    destination_url: HttpUrl
    header_name: str
    header_value: str
    event_type: str


class WebhookOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    api_key: str
    secret: str
    destination_url: str
    header_name: str
    header_value: str
    event_type: str
    active: bool
    created_at: datetime
    note: str = "Store the secret now — it will not be shown again."


class WebhookOutSafe(BaseModel):
    id: int
    api_key: str
    destination_url: str
    header_name: str
    header_value: str
    event_type: str
    active: bool
    created_at: datetime
    secret: str = "***redacted***"

    @classmethod
    def from_model(cls, w) -> "WebhookOutSafe":
        return cls(
            id=w.id,
            api_key=w.api_key,
            destination_url=w.destination_url,
            header_name=w.header_name,
            header_value=w.header_value,
            event_type=w.event_type,
            active=w.active,
            created_at=w.created_at,
        )


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    webhook_id: int
    event_id: str
    status: str
    attempts: int
    last_error: str | None
    received_at: datetime
    delivered_at: datetime | None
