from typing import Optional
from app.schemas.limits import MAX_MONEY, Currency
from pydantic import ConfigDict, BaseModel, Field, field_validator
from app.schemas.datetimes import UtcDatetime
from app.schemas.base import InputModel
class ProductBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=5000)
    unit: str = Field(default="pcs", max_length=50, description="Unit code (pcs, ml, g...) or free text")
    quantity: float = Field(default=0.0, ge=0, le=MAX_MONEY)
    min_quantity: float = Field(default=0.0, ge=0, le=MAX_MONEY)
    price_per_unit: Optional[float] = Field(None, ge=0, le=MAX_MONEY)
    purchase_price: Optional[float] = Field(None, ge=0, le=MAX_MONEY, description="What the salon pays for a unit; the materials cost counts by it")
    currency: Optional[Currency] = Field(None, description="Currency of price_per_unit; the salon's when left out")
    category: Optional[str] = Field(None, max_length=100)
    barcode: Optional[str] = Field(None, max_length=100)
    supplier: Optional[str] = Field(None, max_length=255)
    location: Optional[str] = Field(None, max_length=255)
    is_active: bool = Field(default=True)
    @field_validator("barcode")
    @classmethod
    def blank_barcode_is_none(cls, v):
        # an empty scan field means "no barcode", not a barcode made of nothing
        if v is None:
            return v
        return v.strip() or None
class ProductCreate(InputModel, ProductBase):
    business_id: int
class ProductUpdate(InputModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=5000)
    unit: Optional[str] = Field(None, max_length=50)
    quantity: Optional[float] = Field(None, ge=0, le=MAX_MONEY)
    min_quantity: Optional[float] = Field(None, ge=0, le=MAX_MONEY)
    price_per_unit: Optional[float] = Field(None, ge=0, le=MAX_MONEY)
    purchase_price: Optional[float] = Field(None, ge=0, le=MAX_MONEY)
    currency: Optional[Currency] = None
    category: Optional[str] = Field(None, max_length=100)
    barcode: Optional[str] = Field(None, max_length=100)
    supplier: Optional[str] = Field(None, max_length=255)
    location: Optional[str] = Field(None, max_length=255)
    is_active: Optional[bool] = None
    @field_validator("barcode")
    @classmethod
    def blank_barcode_is_none(cls, v):
        # an empty scan field means "no barcode", not a barcode made of nothing
        if v is None:
            return v
        return v.strip() or None
class ProductOut(ProductBase):
    id: int
    currency: str
    business_id: int
    created_at: UtcDatetime
    updated_at: UtcDatetime
    model_config = ConfigDict(from_attributes=True)
class ProductStockOut(BaseModel):
    id: int
    name: str
    quantity: float
    min_quantity: float
    unit: str
    is_low_stock: bool  
    model_config = ConfigDict(from_attributes=True)
