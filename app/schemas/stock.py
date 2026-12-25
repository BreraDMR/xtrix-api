"""Stock locations, receipts, transfers, counts and the stock journal (I4)."""
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.base import InputModel
from app.schemas.datetimes import UtcDatetime

Quantity = Decimal


class StockLocationIn(InputModel):
    name: str = Field(..., min_length=1, max_length=60)


class StockLocationOut(BaseModel):
    id: int
    name: str


class StockLevelOut(BaseModel):
    location_id: Optional[int] = Field(None, description="null = the main location")
    name: Optional[str] = None
    quantity: Decimal


class ProductStockLevelsOut(BaseModel):
    product_id: int
    total: Decimal
    levels: list[StockLevelOut]


class StockReceiptIn(InputModel):
    product_id: int
    location_id: Optional[int] = Field(None, description="null = the main location")
    quantity: Quantity = Field(..., gt=0, max_digits=14, decimal_places=3)
    unit_cost: Optional[Decimal] = Field(None, ge=0, max_digits=14, decimal_places=2,
                                         description="Purchase price per unit, in the salon currency")
    supplier: Optional[str] = Field(None, max_length=120)
    note: Optional[str] = Field(None, max_length=300)


class StockTransferIn(InputModel):
    product_id: int
    from_location_id: Optional[int] = None
    to_location_id: Optional[int] = None
    quantity: Quantity = Field(..., gt=0, max_digits=14, decimal_places=3)
    note: Optional[str] = Field(None, max_length=300)


class StockCountLine(BaseModel):
    product_id: int
    counted: Quantity = Field(..., ge=0, max_digits=14, decimal_places=3)


class StockCountIn(InputModel):
    location_id: Optional[int] = Field(None, description="null = the main location")
    lines: list[StockCountLine] = Field(..., min_length=1, max_length=500)
    note: Optional[str] = Field(None, max_length=300)


class StockCountResult(BaseModel):
    product_id: int
    before: Decimal
    counted: Decimal
    difference: Decimal


class StockMovementOut(BaseModel):
    id: int
    product_id: int
    kind: Literal["receipt", "transfer", "count", "sale", "return"]
    from_location_id: Optional[int] = None
    to_location_id: Optional[int] = None
    quantity: Decimal
    unit_cost: Optional[Decimal] = None
    currency: Optional[str] = None
    supplier: Optional[str] = None
    note: Optional[str] = None
    occurred_at: UtcDatetime


class ProductSaleIn(InputModel):
    product_id: int
    location_id: Optional[int] = Field(None, description="null = the main location")
    quantity: Quantity = Field(..., gt=0, max_digits=14, decimal_places=3)
    unit_price: Optional[Decimal] = Field(None, ge=0, max_digits=14, decimal_places=2,
                                          description="Defaults to the product's price; required when it has none")
    payment_method: Literal["cash", "card", "transfer", "other"]
    client_id: Optional[int] = None
    visit_id: Optional[int] = None
    specialist_id: Optional[int] = Field(None, description="The master the sale counts for in payroll; "
                                         "null = the visit's master, or the staff member selling")
    note: Optional[str] = Field(None, max_length=300)
    client_request_id: Optional[str] = Field(None, min_length=1, max_length=64,
                                             description="The same id with the same body returns the same sale")


class ProductSaleVoidIn(InputModel):
    reason: str = Field(..., min_length=3, max_length=300)


class ProductSaleOut(BaseModel):
    id: int
    product_id: int
    location_id: Optional[int] = None
    client_id: Optional[int] = None
    visit_id: Optional[int] = None
    specialist_id: Optional[int] = None
    quantity: Decimal
    unit_price: Decimal
    total: Decimal
    currency: str
    payment_method: str
    note: Optional[str] = None
    sold_at: UtcDatetime
    voided: bool
    void_reason: Optional[str] = None
