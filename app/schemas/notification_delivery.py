"""Delivery log contracts: metadata and errors, never the message body or its tokens."""
from typing import Optional

from pydantic import BaseModel

from app.schemas.datetimes import UtcDatetime


class NotificationDeliveryOut(BaseModel):
    id: int
    visit_id: Optional[int] = None
    kind: str
    channel: str
    recipient: str
    status: str
    attempts: int
    provider: Optional[str] = None
    scheduled_at: UtcDatetime
    sent_at: Optional[UtcDatetime] = None
    last_error: Optional[str] = None
    retryable: bool
    created_at: UtcDatetime
    updated_at: UtcDatetime
