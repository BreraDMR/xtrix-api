from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.api.core import channel_accounts

ChannelName = Literal["email", "sms", "whatsapp", "telegram"]
ProviderName = Literal["smtp", "twilio", "bulkgate", "telegram_bot"]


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
    # BulkGate: paste this into the application's "URL delivery reports"; empty without PUBLIC_API_URL
    # the address to paste into the provider: BulkGate's delivery reports (C7), Twilio's webhook for incoming
    # messages and statuses (C6); null without PUBLIC_API_URL
    delivery_report_url: str | None = None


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
