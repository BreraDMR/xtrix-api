from datetime import datetime
from typing import Literal, Optional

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
    # C10: a staff member took the conversation over from the AI
    ai_paused: bool = False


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


class AiSettingsIn(BaseModel):
    """C10: suggest - the staff send what the AI wrote; auto - the AI sends."""
    mode: Literal["suggest", "auto"]


class AiSettingsOut(BaseModel):
    mode: str
    # the paid feature ai_admin; without it nothing is answered whatever the mode
    enabled: bool


class AiPauseIn(BaseModel):
    paused: bool


class SuggestionSendIn(BaseModel):
    # empty - send the suggestion as it is
    text: Optional[str] = Field(None, max_length=4096)
