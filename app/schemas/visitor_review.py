"""W46: the visitor's rating of a completed visit, from the cabinet or the app."""
from typing import Optional

from pydantic import BaseModel, Field

from app.schemas.base import InputModel


class VisitorReviewOut(BaseModel):
    # the visit can be rated (or the rating changed) now
    available: bool
    rating: Optional[int] = None
    comment: Optional[str] = None
    # the salon's Google review link while the visit can be rated: shown whatever the rating (D9, no gating)
    google_review_url: Optional[str] = None


class VisitorReviewIn(InputModel):
    rating: int = Field(..., ge=1, le=5)
    comment: Optional[str] = Field(None, max_length=2000)
