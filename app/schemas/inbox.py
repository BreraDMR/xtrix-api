from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class ConversationOut(BaseModel):
    id: int
    channel: str
    # empty for a lead from an unknown chat
    client_id: Optional[int] = None
    client_name: Optional[str] = None
    title: str
    last_text: str
    last_message_at: datetime
    unread: int


class ConversationMessageOut(BaseModel):
    id: int
    direction: str
    text: str
    status: str
    error: Optional[str] = None
    created_at: datetime


class ConversationReplyIn(BaseModel):
    text: str = Field(max_length=4096)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Must not be empty")
        return value.strip()
