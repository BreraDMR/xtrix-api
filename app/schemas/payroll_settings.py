from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.base import InputModel

# as in Altegio: keep materials off the pay, take their full cost, or the cost times the commission rate
MaterialsMode = Literal['none', 'full', 'commission']


class PayrollSettingsIn(InputModel):
    materials_mode: MaterialsMode = Field(..., description="none | full | commission")


class PayrollSettingsOut(BaseModel):
    materials_mode: MaterialsMode
