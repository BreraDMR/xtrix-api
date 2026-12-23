"""I5: the salon's own GA4 and Meta Pixel ids, kept in the `web_analytics` feature row's config."""
from typing import Optional

from sqlalchemy.orm import Session

from app.api.core import features
from app.db.models.business_feature import BusinessFeature
from app.schemas.public_booking import PublicAnalyticsOut

FEATURE = "web_analytics"


def ids_of(db: Session, business_id: int) -> dict:
    row = db.get(BusinessFeature, (business_id, FEATURE))
    config = dict(row.config or {}) if row is not None else {}
    return {"ga4_id": config.get("ga4_id"), "meta_pixel_id": config.get("meta_pixel_id")}


def public_analytics(db: Session, business_id: int) -> Optional[PublicAnalyticsOut]:
    """What the public page may load, or None: off, or nothing set."""
    if not features.is_enabled(db, business_id, FEATURE):
        return None
    ids = ids_of(db, business_id)
    return PublicAnalyticsOut(**ids) if any(ids.values()) else None
