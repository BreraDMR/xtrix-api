from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.base import InputModel
from app.schemas.datetimes import UtcDatetime


class SmsPackOut(BaseModel):
    code: str
    parts: int
    price: Decimal = Field(..., description="Final price, nothing is added to it")
    currency: str


class SmsStateOut(BaseModel):
    parts_left: int
    full_level: int = Field(..., description="What the balance was right after the last top-up")
    low: bool = Field(..., description="A fifth of full_level or less is left")
    own_account: bool = Field(..., description="SMS leave through the salon's own account and spend no parts")
    delivery_enabled: bool = Field(..., description="false: this installation sends no SMS yet")
    checkout_available: bool
    spent_30d: int
    packs: list[SmsPackOut]


class SmsLedgerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: Literal["purchase", "gift", "grant", "spend", "refund"]
    parts: int = Field(..., description="Signed: a spend is negative")
    amount: Optional[Decimal] = None
    currency: Optional[str] = None
    created_at: UtcDatetime


class SmsCheckoutIn(InputModel):
    model_config = ConfigDict(extra="forbid")

    pack: Literal["sms_300", "sms_1000", "sms_3000", "sms_5000"]
    client_request_id: str = Field(
        ..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$",
        description="A retry key made by the page; the same key gives the same session")


class SmsCheckoutOut(BaseModel):
    session_id: str
    url: str
