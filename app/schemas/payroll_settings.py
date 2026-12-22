from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.base import InputModel

# as in Altegio: keep materials off the pay, take their full cost, or the cost times the commission rate
MaterialsMode = Literal['none', 'full', 'commission']


class PayrollSettingsIn(InputModel):
    """Only the fields sent change. A field sent as null is refused (the defaults are not validated)."""
    materials_mode: MaterialsMode = Field(None, description="none | full | commission")
    tips_enabled: bool = Field(None, description="Show the tip field on visits and count tips in payroll")
    tips_share: float = Field(None, ge=0, le=100, description="The master's part of a tip, %")
    sales_share: float = Field(None, ge=0, le=100, description="The master's part of the product sales counted for them, %")


class PayrollSettingsOut(BaseModel):
    materials_mode: MaterialsMode
    tips_enabled: bool
    tips_share: float
    sales_share: float
