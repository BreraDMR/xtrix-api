"""Recurring visits (H1): one request books a series; each visit goes through the ordinary booking.

Every occurrence is created by the same `create_visit` as a single booking - permissions, the client,
service and specialist checks, the no-double-booking rule. A taken time (409) is skipped and reported;
any other refusal of the first visit stops the series before anything is booked. Times repeat on the
salon's wall clock, so 10:00 stays 10:00 after the clock change.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.section_access import section_editor
from app.api.core.permissions import get_user_business_id
from app.api.v1.endpoints import visits as visit_endpoints
from app.db.models.business import Business
from app.db.models.user import User
from app.db.models.visit import Visit
from app.db.models.visit_series import VisitSeries
from app.schemas.visit import (SeriesCancelIn, SeriesCancelOut, VisitSeriesIn, VisitSeriesOut, VisitSeriesShowOut,
                               VisitUpdate)

router = APIRouter()
staff = deps.role_required("admin", "business_owner", "specialist", "employee")


def _zone(db: Session, business_id: int) -> ZoneInfo:
    business = db.get(Business, business_id)
    try:
        return ZoneInfo(business.timezone or "UTC") if business else ZoneInfo("UTC")
    except Exception:
        return ZoneInfo("UTC")


def _shift(moment: datetime, days: int, zone: ZoneInfo) -> datetime:
    aware = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    wall = aware.astimezone(zone).replace(tzinfo=None) + timedelta(days=days)
    # naive UTC, as the visit schema stores it (model_copy below does not validate again)
    return wall.replace(tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)


def _code(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, dict) and detail.get("code"):
        return str(detail["code"])
    return "time_slot_taken" if exc.status_code == 409 else "not_booked"


def _series(db: Session, user: User, series_id: int, locale: str) -> VisitSeries:
    business_id = get_user_business_id(user, db)
    series = db.get(VisitSeries, series_id)
    if series is None or not business_id or series.business_id != business_id:
        raise HTTPException(status_code=404, detail=_("visit_series_not_found", locale))
    return series


@router.post("", response_model=VisitSeriesOut, summary="Book a series of recurring visits")
def create_series(
    payload: VisitSeriesIn,
    request: Request,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(staff),
    locale: str = Depends(deps.get_locale),
):
    business_id = get_user_business_id(current_user, db)
    if not business_id:
        raise HTTPException(status_code=404, detail=_("business_not_found", locale))
    zone = _zone(db, business_id)
    step = payload.interval * (7 if payload.every == "week" else 1)
    series = None
    created, skipped = [], []
    for k in range(payload.count):
        first = payload.visit
        update = {"date_start": _shift(first.date_start, k * step, zone)}
        if first.client_request_id:
            # XT-1169: each copy its own key, so a resent series gives back its visits instead of one visit 4 times
            update["client_request_id"] = f"{first.client_request_id[:58]}-s{k}"
        if first.date_end is not None:
            update["date_end"] = _shift(first.date_end, k * step, zone)
        try:
            visit = visit_endpoints.create_visit(visit=first.model_copy(update=update), request=request, db=db,
                                                 current_user=current_user, locale=locale)
        except HTTPException as exc:
            db.rollback()
            if not created and not skipped and exc.status_code != 409:
                raise  # the first booking is refused for a reason that repeats: book nothing
            skipped.append({"date_start": update["date_start"], "code": _code(exc)})
            continue
        if series is None:
            series = VisitSeries(business_id=business_id, every=payload.every, interval=payload.interval,
                                 count=payload.count, created_by=current_user.id)
            db.add(series)
            db.flush()
        visit_id = visit.id if hasattr(visit, "id") else visit["id"]
        db.query(Visit).filter(Visit.id == visit_id).update({"series_id": series.id})
        db.commit()
        created.append(visit_id)
    if series is None:
        raise HTTPException(status_code=409, detail=_("visit_series_nothing_booked", locale))
    return {"series_id": series.id, "created": created, "skipped": skipped}


@router.get("/{series_id}", response_model=VisitSeriesShowOut, summary="A series and its visits")
def show_series(
    series_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(staff),
    locale: str = Depends(deps.get_locale),
):
    series = _series(db, current_user, series_id, locale)
    rows = (db.query(Visit).filter(Visit.series_id == series.id, Visit.business_id == series.business_id,
                                   Visit.deleted_at.is_(None)).order_by(Visit.date_start, Visit.id).all())
    return {"id": series.id, "every": series.every, "interval": series.interval, "count": series.count,
            "visits": [{"id": v.id, "date_start": v.date_start, "status": v.status} for v in rows]}


@router.post("/{series_id}/cancel", response_model=SeriesCancelOut, summary="Cancel this visit and the following",
             dependencies=[Depends(section_editor("visits"))])
def cancel_series(
    series_id: int,
    payload: SeriesCancelIn,
    request: Request,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(staff),
    locale: str = Depends(deps.get_locale),
):
    series = _series(db, current_user, series_id, locale)
    since = utcnow()
    if payload.from_visit_id is not None:
        anchor = db.query(Visit).filter(Visit.id == payload.from_visit_id, Visit.series_id == series.id).first()
        if anchor is None:
            raise HTTPException(status_code=404, detail=_("visit_not_found", locale))
        since = anchor.date_start
    ids = [row.id for row in db.query(Visit.id).filter(
        Visit.series_id == series.id, Visit.business_id == series.business_id, Visit.deleted_at.is_(None),
        Visit.date_start >= since, Visit.status == "planned").order_by(Visit.date_start, Visit.id)]
    cancelled = []
    for visit_id in ids:
        # the ordinary change: access checks, notifications and the journal as for one visit
        visit_endpoints.update_visit(visit_id=visit_id, payload=VisitUpdate(status="cancelled"), request=request,
                                     db=db, current_user=current_user, locale=locale)
        cancelled.append(visit_id)
    return {"cancelled": cancelled}
