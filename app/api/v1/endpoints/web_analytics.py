"""I5: the salon's own GA4 and Meta Pixel ids for its public booking page.

Stored in the `web_analytics` feature row's config (no migration). The public salon card carries the ids only
while the feature is on; the page asks the visitor before loading anything (web).
"""
import re
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import features
from app.api.core.web_analytics import FEATURE, ids_of
from app.api.v1.endpoints.salon_exit import _salon
from app.db.models.business_feature import BusinessFeature
from app.db.models.user import User
from app.schemas.errors import invalid

router = APIRouter()
GA4 = re.compile(r"^G-[A-Z0-9]{4,16}$")
PIXEL = re.compile(r"^[0-9]{6,20}$")


class WebAnalyticsIn(BaseModel):
    enabled: bool
    ga4_id: Optional[str] = None
    meta_pixel_id: Optional[str] = None

    @field_validator("ga4_id")
    @classmethod
    def ga4_shape(cls, value: Optional[str]) -> Optional[str]:
        value = (value or "").strip().upper() or None
        if value is not None and not GA4.match(value):
            raise invalid("invalid_ga4_id", "A GA4 measurement id looks like G-XXXXXXXXXX")
        return value

    @field_validator("meta_pixel_id")
    @classmethod
    def pixel_shape(cls, value: Optional[str]) -> Optional[str]:
        value = (value or "").strip() or None
        if value is not None and not PIXEL.match(value):
            raise invalid("invalid_meta_pixel_id", "A Meta Pixel id is 6-20 digits")
        return value


class WebAnalyticsOut(BaseModel):
    enabled: bool
    ga4_id: Optional[str] = None
    meta_pixel_id: Optional[str] = None


@router.get("", response_model=WebAnalyticsOut, summary="The salon's GA4 and Meta Pixel for its booking page")
def get_web_analytics(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business = _salon(db, current_user, locale)
    return WebAnalyticsOut(enabled=features.is_enabled(db, business.id, FEATURE), **ids_of(db, business.id))


@router.put("", response_model=WebAnalyticsOut, summary="Set the salon's GA4 and Meta Pixel ids and switch them")
def put_web_analytics(
    payload: WebAnalyticsIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business = _salon(db, current_user, locale)
    features.set_enabled(db, business.id, FEATURE, payload.enabled, locale)
    db.flush()
    row = db.get(BusinessFeature, (business.id, FEATURE))
    row.config = {"ga4_id": payload.ga4_id, "meta_pixel_id": payload.meta_pixel_id}
    db.commit()
    return WebAnalyticsOut(enabled=features.is_enabled(db, business.id, FEATURE), **ids_of(db, business.id))
