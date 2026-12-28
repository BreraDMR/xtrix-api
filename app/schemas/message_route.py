from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.messaging_catalog import MessageChannel, MessagePurpose

MessageRoute = Literal["free", "sms_backup", "sms", "whatsapp_backup", "whatsapp", "off"]
WaitlistRoute = Literal["free", "sms", "off"]
RouteReason = Literal["sms_no_credit", "sms_delivery_off", "whatsapp_not_connected"]


class MessageRouteOptionOut(BaseModel):
    route: MessageRoute
    available: bool = Field(..., description="false: it can be saved, but messages go the free way until it works")
    reason: Optional[RouteReason] = None


class MessageRouteOut(BaseModel):
    kind: str
    purpose: MessagePurpose
    editable: bool
    route: Optional[MessageRoute] = Field(None, description="null for kinds whose way is fixed")
    channels: list[MessageChannel] = Field(..., description="Every channel this kind can use, as in GET /offers/messaging")
    options: list[MessageRouteOptionOut] = Field(default_factory=list)
    messages_30d: int = Field(0, description="Messages of this kind the last 30 days would have sent")
    unreachable_30d: int = Field(0, description="Of those, to clients with neither an e-mail nor a chat with the bot")


class MessageRoutesOut(BaseModel):
    items: list[MessageRouteOut]


class MessageRoutesChange(BaseModel):
    """Only the kinds given change; the rest stay."""
    model_config = ConfigDict(extra="forbid")

    booking_created: MessageRoute = "free"
    booking_reminder: MessageRoute = "free"
    booking_changed: MessageRoute = "free"
    booking_cancelled: MessageRoute = "free"
    waitlist_offer: WaitlistRoute = "free"


class MessageRoutesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    routes: MessageRoutesChange
