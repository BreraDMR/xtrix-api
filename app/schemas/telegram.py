from pydantic import BaseModel

from app.schemas.datetimes import UtcDatetime

class TelegramStatusOut(BaseModel):
    linked: bool
    username: str | None = None
    linked_at: UtcDatetime | None = None
    # null when the service bot is not set up on this server
    bot_username: str | None = None

class TelegramLinkOut(BaseModel):
    url: str
    expires_at: UtcDatetime
