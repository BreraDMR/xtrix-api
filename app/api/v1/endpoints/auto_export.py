"""D10: the owner's schedule for exports of the salon's data (app/api/core/auto_export.py)."""
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import auto_export, features
from app.api.core.config import settings
from app.api.core.i18n import _
from app.api.v1.endpoints.salon_exit import _salon
from app.db.models.business_feature import BusinessFeature
from app.db.models.user import User
from app.schemas.datetimes import UtcDatetime

router = APIRouter()

# free 24 / 12 / 6 h and the paid 4 h / 15 min, which are refused with the plan's wording for now
Interval = Literal[1440, 720, 360, 240, 15]


class AutoExportIn(BaseModel):
    enabled: bool
    interval_minutes: Interval = Field(1440, description="1440, 720, 360 - free; 240 and 15 - paid, refused for now")
    channel: Literal["email", "telegram"] = Field(
        "email", description="telegram - the Xtrix bot when the owner linked a chat, otherwise e-mail")


class AutoExportOut(BaseModel):
    enabled: bool
    interval_minutes: int
    channel: Literal["email", "telegram"]
    delivery_enabled: bool = Field(..., description="Platform switch: false - nothing is sent yet, whatever the salon chose")
    last_sent_at: Optional[UtcDatetime] = None


def _out(db: Session, business_id: int) -> AutoExportOut:
    row = db.get(BusinessFeature, (business_id, auto_export.FEATURE))
    config = auto_export.config_of(row)
    last: Optional[datetime] = auto_export.last_sent_at(db, business_id)
    return AutoExportOut(enabled=features.is_enabled(db, business_id, auto_export.FEATURE), **config,
                         delivery_enabled=settings.auto_export_delivery_enabled, last_sent_at=last)


@router.get("", response_model=AutoExportOut, summary="The salon's scheduled data export")
def get_auto_export(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    return _out(db, _salon(db, current_user, locale).id)


@router.put("", response_model=AutoExportOut, summary="Switch the scheduled data export, pick the interval and channel")
def put_auto_export(
    payload: AutoExportIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business = _salon(db, current_user, locale)
    if payload.interval_minutes in auto_export.PAID_INTERVALS:
        raise HTTPException(status_code=409, detail={"code": "auto_export_paid_interval",
                                                     "message": _("auto_export_paid_interval", locale)})
    features.set_enabled(db, business.id, auto_export.FEATURE, payload.enabled, locale)
    row = db.get(BusinessFeature, (business.id, auto_export.FEATURE))
    if row is None:   # set_enabled has just added it; make it visible to the query
        db.flush()
        row = db.get(BusinessFeature, (business.id, auto_export.FEATURE))
    row.config = {"interval_minutes": payload.interval_minutes, "channel": payload.channel}
    db.commit()
    return _out(db, business.id)
