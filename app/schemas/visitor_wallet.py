"""The visitor's points, cashback and certificates, salon by salon."""
from typing import Optional

from pydantic import BaseModel, Field

from app.schemas.client_portal import ClientPortalCertificateOut
from app.schemas.loyalty import CashbackBalanceOut


class VisitorWalletSalon(BaseModel):
    business_id: int
    business_name: str
    points: float = 0.0
    cashback: Optional[float] = None
    cashback_currency: Optional[str] = None
    cashback_balances: list[CashbackBalanceOut] = Field(default_factory=list)
    level_name: Optional[str] = None
    level_benefits: Optional[str] = None
    certificates: list[ClientPortalCertificateOut] = Field(default_factory=list)


class VisitorWalletOut(BaseModel):
    salons: list[VisitorWalletSalon]
