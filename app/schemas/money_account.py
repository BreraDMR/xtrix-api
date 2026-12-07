"""Salon money accounts (I3)."""
from datetime import date
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.datetimes import UtcDatetime
from app.schemas.limits import Currency

AccountKind = Literal["cash", "bank", "card", "other"]
Method = Literal["cash", "card", "transfer", "other"]
Amount = Decimal


class MoneyAccountCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    kind: AccountKind
    currency: Optional[Currency] = Field(None, description="Defaults to the salon currency")
    payment_methods: list[Method] = Field(default_factory=list, description="Payment methods that land here")
    opening_balance: Amount = Field(Decimal("0"), max_digits=14, decimal_places=2)
    opening_date: Optional[date] = Field(None, description="Defaults to today")


class MoneyAccountUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=60)
    payment_methods: Optional[list[Method]] = None
    archived: Optional[bool] = None


class MoneyAccountOut(BaseModel):
    id: int
    name: str
    kind: str
    currency: str
    payment_methods: list[str]
    opening_balance: Decimal
    opening_date: date
    balance: Decimal
    archived: bool


class MoneyTransferIn(BaseModel):
    from_account_id: int
    to_account_id: int
    amount: Amount = Field(..., gt=0, max_digits=14, decimal_places=2)
    note: Optional[str] = Field(None, max_length=300)
    occurred_at: Optional[UtcDatetime] = None


class MoneyEntryIn(BaseModel):
    amount: Amount = Field(..., max_digits=14, decimal_places=2, description="+ income, - outgoing")
    reason: str = Field(..., min_length=3, max_length=300)
    occurred_at: Optional[UtcDatetime] = None


class StatementLine(BaseModel):
    kind: Literal["visit", "expense", "transfer", "entry"]
    ref_id: int
    date: UtcDatetime
    amount: Decimal
    balance: Decimal
    note: Optional[str] = None
    counterpart_account_id: Optional[int] = None


class StatementOut(BaseModel):
    opening_balance: Decimal
    closing_balance: Decimal
    lines: list[StatementLine]
