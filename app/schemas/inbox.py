from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class InboxConversationOut(BaseModel):
    id: int
    channel: str
    # empty for a lead from an unknown chat
    client_id: Optional[int] = None
    client_name: Optional[str] = None
    title: str
    last_text: str
    last_message_at: datetime
    unread: int


class InboxMessageOut(BaseModel):
    id: int
    direction: str
    text: str
    status: str
    error: Optional[str] = None
    created_at: datetime


class InboxReplyIn(BaseModel):
    text: str = Field(max_length=4096)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Must not be empty")
        return value.strip()


class InboxAttachClientIn(BaseModel):
    client_id: int
