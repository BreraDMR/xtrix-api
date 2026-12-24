from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ChannelChainIn(BaseModel):
    enabled: bool
    # the order a visit message falls back in; the salon's own verified accounts only
    channels: list[Literal["whatsapp", "sms"]] = Field(default_factory=list, max_length=2)

    @field_validator("channels")
    @classmethod
    def _once_each(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Each channel at most once")
        return value


class ChannelChainOut(BaseModel):
    enabled: bool
    channels: list[str]
    # chain channels the salon has a verified account for
    available: list[str]
    # false: the server does not let chains send yet (CHANNEL_CHAIN_DELIVERY_ENABLED)
    delivery_enabled: bool
