from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.schemas.datetimes import UtcDatetime


class InvoiceParty(BaseModel):
    name: str
    address: str | None = None
    ico: str | None = None
    dic: str | None = None
    registry: str | None = None
    vat_payer: bool | None = None
    bank_account: str | None = None


class InvoiceLine(BaseModel):
    description: str
    period: str | None = None
    total: Decimal


class InvoiceOut(BaseModel):
    id: int
    number: str
    issued_on: date
    supplied_on: date
    due_on: date
    currency: str
    total: Decimal
    base: Decimal | None = None
    vat: Decimal | None = None
    vat_rate: Decimal | None = None
    seller: InvoiceParty
    buyer: InvoiceParty
    lines: list[InvoiceLine]
    method: str = "card"
    paid_at: UtcDatetime | None = None
    model_config = ConfigDict(from_attributes=True)


class BankTransferIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: int


class BankTransferOut(InvoiceOut):
    """The invoice to pay by transfer, with the account to send the money to."""
    bank_account: str


class UnpaidInvoiceOut(BaseModel):
    """A bank transfer invoice waiting for the money, for platform admins (I3)."""
    id: int
    number: str
    issued_on: date
    due_on: date
    currency: str
    total: Decimal
    buyer: InvoiceParty
    payer_email: str | None = None
