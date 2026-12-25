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
    # R14: the language the client writes in, once a translation recognised it
    client_language: Optional[str] = None


class InboxMessageOut(BaseModel):
    id: int
    direction: str
    text: str
    status: str
    error: Optional[str] = None
    created_at: datetime
    # R14: an answer sent translated - what the person wrote; `text` is what the client got
    original_text: Optional[str] = None
    # R14: a client's message in the reader's language
    translation: Optional[str] = None
    translation_language: Optional[str] = None


class InboxReplyIn(BaseModel):
    text: str = Field(max_length=4096)
    # R14: send this translation of `text` instead (from translation-preview); `text` stays as the original
    translation: Optional[str] = Field(None, max_length=4096)
    # the person saw the facts the translation lost or changed and sends it anyway
    accept_mismatches: bool = False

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


class TranslationSettingsOut(BaseModel):
    """R14: the salon's switch and the language the signed-in person reads and writes chats in."""
    enabled: bool
    language: Optional[str] = None
    languages: list[str]


class TranslationSettingsIn(BaseModel):
    enabled: Optional[bool] = None
    language: Optional[str] = Field(None, max_length=5)

    @field_validator("language")
    @classmethod
    def _known(cls, value: Optional[str]) -> Optional[str]:
        from app.api.core.chat_translation import LANGUAGES
        if value is None:
            return None
        value = value.strip().lower()
        if value not in LANGUAGES:
            raise ValueError("Unknown language")
        return value


class TranslationPreviewIn(BaseModel):
    text: str = Field(min_length=1, max_length=4096)


class TranslationPreviewOut(BaseModel):
    translation: str
    # the client's language
    language: str
    # numbers, times, prices, links and e-mails of the original missing from the translation
    mismatches: list[str]
