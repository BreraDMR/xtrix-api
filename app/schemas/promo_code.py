"""Salon promo codes (I6a)."""
from datetime import date
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, Field, model_validator

from app.schemas.errors import invalid


class PromoCodeCreate(BaseModel):
    code: str = Field(..., min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_-]+$",
                      description="Letters, digits, - and _; case does not matter")
    percent: Optional[Decimal] = Field(None, gt=0, le=100, max_digits=5, decimal_places=2,
                                       description="Discount in % of the visit price")
    amount: Optional[Decimal] = Field(None, gt=0, max_digits=14, decimal_places=2,
                                      description="Discount in the salon currency")
    starts_on: Optional[date] = None
    ends_on: Optional[date] = None
    max_uses: Optional[int] = Field(None, ge=1, le=1_000_000, description="Across all clients; empty = no limit")
    once_per_client: bool = True

    @model_validator(mode="after")
    def _one_kind(self):
        if (self.percent is None) == (self.amount is None):
            raise invalid("promo_code_kind", "Give either percent or amount")
        if self.starts_on and self.ends_on and self.starts_on > self.ends_on:
            raise invalid("invalid_date_range", "The code ends before it starts")
        return self


class PromoCodeUpdate(BaseModel):
    is_active: Optional[bool] = None
    ends_on: Optional[date] = None
    max_uses: Optional[int] = Field(None, ge=1, le=1_000_000)


class PromoCodeOut(BaseModel):
    id: int
    code: str
    percent: Optional[Decimal]
    amount: Optional[Decimal]
    currency: Optional[str]
    starts_on: Optional[date]
    ends_on: Optional[date]
    max_uses: Optional[int]
    once_per_client: bool
    is_active: bool
    uses: int


class PromoCodeApply(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    client_id: int
    visit_id: int


class PromoCodeApplied(BaseModel):
    promo_code_id: int
    discount_amount: Decimal
    currency: str
