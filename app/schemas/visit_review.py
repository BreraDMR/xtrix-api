"""Review requests after a visit (D9)."""
from typing import Optional

from pydantic import BaseModel, Field

from app.schemas.base import InputModel
from app.schemas.datetimes import UtcDatetime


class PublicReviewOut(BaseModel):
    business_name: str
    service_name: Optional[str] = None
    visit_time: str
    # the salon's Google review link: shown to everyone, whatever the rating
    google_review_url: Optional[str] = None
    rating: Optional[int] = None
    comment: Optional[str] = None


class PublicReviewIn(InputModel):
    token: str = Field(..., min_length=8, max_length=500)
    rating: int = Field(..., ge=1, le=5)
    comment: Optional[str] = Field(None, max_length=2000)


class SalonReviewOut(BaseModel):
    id: int
    rating: int
    comment: Optional[str] = None
    answered_at: UtcDatetime
    client_id: int
    client_name: Optional[str] = None
    visit_id: int
    visit_start: Optional[UtcDatetime] = None
    service_name: Optional[str] = None
