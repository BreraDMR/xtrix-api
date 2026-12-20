from pydantic import BaseModel, Field

from app.schemas.base import InputModel

from app.schemas.datetimes import UtcDatetime

class TelegramStatusOut(BaseModel):
    linked: bool
    username: str | None = None
    linked_at: UtcDatetime | None = None
    # null when the service bot is not set up on this server
    bot_username: str | None = None
    # after the password, a one-time code from the bot is asked at login
    login_codes: bool = False

class TelegramLinkOut(BaseModel):
    url: str
    expires_at: UtcDatetime

class TelegramLoginCodesIn(InputModel):
    enabled: bool
    code: str = Field(..., pattern=r"^\d{6}$", description="Six-digit code the bot sent for this change")

class TelegramLoginCodesOut(BaseModel):
    login_codes: bool
