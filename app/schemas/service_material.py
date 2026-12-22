from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.base import InputModel


class ServiceMaterialIn(InputModel):
    product_id: int = Field(..., gt=0)
    quantity: Decimal = Field(..., gt=0, max_digits=12, decimal_places=3,
                              description="How much of the product one service uses up, in the product's unit")


class ServiceMaterialsIn(InputModel):
    materials: List[ServiceMaterialIn] = Field(default_factory=list, max_length=50,
                                               description="The whole list; replaces the service's norms")

    @field_validator("materials")
    @classmethod
    def one_row_per_product(cls, rows):
        ids = [row.product_id for row in rows]
        if len(ids) != len(set(ids)):
            raise ValueError("Each product only once")
        return rows


class ServiceMaterialOut(BaseModel):
    product_id: int
    product_name: str
    unit: Optional[str] = None
    quantity: Decimal
