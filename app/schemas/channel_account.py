from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.core import channel_accounts

ChannelName = Literal["email", "sms", "whatsapp", "telegram", "instagram"]
ProviderName = Literal["smtp", "twilio", "bulkgate", "telegram_bot", "meta_instagram"]


class ChannelAccountIn(BaseModel):
    channel: ChannelName
    provider: ProviderName
    sender: str = Field(min_length=1, max_length=255)
    # write-only: the API never sends them back
    credentials: dict[str, str]

    @model_validator(mode="after")
    def _fits_provider(self):
        spec = channel_accounts.provider_for(self.channel, self.provider)
        if spec is None:
            raise ValueError(f"{self.provider} does not send {self.channel}")
        if set(self.credentials) != set(spec.credential_fields):
            raise ValueError(f"{self.provider} needs exactly: {', '.join(spec.credential_fields)}")
        if any(not value.strip() or len(value) > channel_accounts.MAX_SECRET_LENGTH for value in self.credentials.values()):
            raise ValueError("Every key must be filled in and at most 2048 characters long")
        sender = channel_accounts.normalize_sender(self.channel, self.sender, self.provider)
        if sender is None:
            raise ValueError(f"The sender does not look like a {self.channel} sender")
        self.sender = sender
        return self


class ChannelAccountOut(BaseModel):
    id: int
    channel: str
    provider: str
    sender: str
    status: str
    # which keys are stored; their values are never returned
    credential_fields: list[str]
    last_error: str | None = None
    # the address to paste into the provider: BulkGate's delivery reports (C7), Twilio's webhook for incoming
    # messages and statuses (C6), Meta's webhook for Instagram Direct (C12); null without PUBLIC_API_URL
    delivery_report_url: str | None = None
    # C12: the verify token Meta asks for next to the webhook address (Instagram only)
    webhook_verify_token: str | None = None
    # C11: the salon's bot connected to the owner's own Telegram account (Telegram Business); telegram only
    telegram_business: "TelegramBusinessOut | None" = None
    # C6: WhatsApp through Twilio - the salon's approved templates per notification kind
    whatsapp_templates: dict[str, "WhatsAppTemplate"] | None = None


class TelegramBusinessOut(BaseModel):
    # pending - connected in Telegram, waiting for the owner here; active - messages land in the inbox
    status: Literal["pending", "active"]
    name: str
    username: str | None = None
    # the owner let the bot answer in Telegram's settings
    can_reply: bool


class ChannelAccountsOut(BaseModel):
    # false: the server has no CHANNEL_ACCOUNT_KEYS, so salons can't save keys yet
    keys_available: bool
    accounts: list[ChannelAccountOut]


class ChannelCapabilitiesOut(BaseModel):
    can_start_conversation: bool
    reply_window_hours: int | None
    needs_template: bool
    max_length: int | None


class ChannelProviderOut(BaseModel):
    channel: str
    provider: str
    credential_fields: list[str]
    capabilities: ChannelCapabilitiesOut


class ChannelAccountTestOut(BaseModel):
    # sent | captured | skipped | failed; only "sent" verifies the account
    result: str
    error: str | None = None
    account: ChannelAccountOut


class WhatsAppTemplate(BaseModel):
    """An approved Twilio content template (C6): its ContentSid and which values fill {{1}}, {{2}}... in order."""
    model_config = ConfigDict(extra="forbid")
    content_sid: str = Field(..., pattern=r"^HX[0-9a-f]{32}$")
    variables: list[Literal["name", "when", "service", "team", "link"]] = Field(default_factory=list, max_length=10)


class WhatsAppTemplatesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    templates: dict[Literal["booking_created", "booking_reminder", "booking_changed", "booking_cancelled"],
                    WhatsAppTemplate] = Field(default_factory=dict)


ChannelAccountOut.model_rebuild()
