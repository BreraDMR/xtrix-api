from typing import Optional

from pydantic import BaseModel, Field

from app.schemas.base import InputModel
from app.schemas.limits import MAX_MONEY


class VisitTipIn(InputModel):
    amount: Optional[float] = Field(..., ge=0, le=MAX_MONEY, description="The tip in the visit's currency; null - no tip")


class VisitTipOut(BaseModel):
    visit_id: int
    amount: Optional[float] = None
    currency: Optional[str] = None
