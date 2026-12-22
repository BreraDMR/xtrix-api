from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.base import InputModel


class VisitWorkIn(InputModel):
    formula: Optional[str] = Field(None, max_length=5000, description="Formula / mix used in the visit")


class VisitPhotoOut(BaseModel):
    id: int
    kind: Literal["before", "after"]
    filename: str
    content_type: str
    size_bytes: int
    uploaded_at: datetime
    url: str


class VisitWorkOut(BaseModel):
    visit_id: int
    formula: Optional[str] = None
    updated_at: Optional[datetime] = None
    updated_by_name: Optional[str] = None
    photos: list[VisitPhotoOut] = []


class ClientWorkOut(VisitWorkOut):
    date_start: datetime
    service_name: Optional[str] = None
