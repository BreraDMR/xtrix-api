from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class InvoiceParty(BaseModel):
    name: str
    address: str | None = None
    ico: str | None = None
    dic: str | None = None
    registry: str | None = None
    vat_payer: bool | None = None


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
    model_config = ConfigDict(from_attributes=True)
