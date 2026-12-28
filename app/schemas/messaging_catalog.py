from decimal import Decimal
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

MessageChannel = Literal["email", "telegram", "whatsapp", "sms"]
MessagePurpose = Literal["service", "marketing"]
# included - part of the subscription; provider_account - the salon's own provider account bills the salon directly;
# prepaid_packs - bought from Xtrix in packs (GET /businesses/me/sms)
MessageBilling = Literal["included", "provider_account", "prepaid_packs"]


class MessageUnitCostOut(BaseModel):
    country: str = Field(..., min_length=2, max_length=2, description="ISO country of the recipient's number")
    currency: str = Field(..., min_length=3, max_length=3)
    price_from: Decimal = Field(..., ge=0, description="Price per message, lower end")
    price_to: Decimal = Field(..., ge=0, description="Price per message, upper end")
    purpose: Optional[MessagePurpose] = Field(default=None, description="Set when the price depends on the purpose")


class ProviderFeeOut(BaseModel):
    price: Decimal = Field(..., ge=0, description="Provider's own fee per message on top of the unit cost")
    currency: str = Field(..., min_length=3, max_length=3)


class MessageChannelOut(BaseModel):
    channel: MessageChannel
    billing: MessageBilling
    provider: Optional[str] = Field(default=None, description="Provider whose account the salon connects")
    unit_costs: List[MessageUnitCostOut] = Field(default_factory=list)
    provider_fee: Optional[ProviderFeeOut] = None


class MessageKindOut(BaseModel):
    kind: str = Field(..., description="Message kind; the client translates it")
    purpose: MessagePurpose = Field(..., description="service needs no marketing consent; marketing does")
    channels: List[MessageChannel]


class MessagingCatalogOut(BaseModel):
    version: str
    channels: List[MessageChannelOut]
    kinds: List[MessageKindOut]
