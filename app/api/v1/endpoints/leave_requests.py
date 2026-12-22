"""Masters' requests for a vacation, sick leave or a day off (R13).

A master asks for their own days. The salon's managers (owner, co-owners, admins) see all requests of the salon,
approve or reject them. Approval closes the days in the master's schedule, but stops at visits the master still has
on those days until the manager says they have seen them.
"""
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.availability import salon_zone
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.permissions import get_staff_record, require_business_id
from app.db.models.business import Business
from app.db.models.client import Client
from app.db.models.leave_request import LeaveRequest
from app.db.models.schedule_exception import ScheduleException
from app.db.models.user import User
from app.db.models.visit import Visit
from app.db.models.visit_item import VisitItem
from app.schemas.leave_request import (
    LeaveApproveIn, LeaveRejectIn, LeaveRequestCreate, LeaveRequestOut, LeaveStatus, LeaveVisitOut,
)

router = APIRouter()

STAFF_ROLES = ("admin", "business_owner", "specialist", "employee")
MAX_DAYS = 92
STANDING = ("pending", "approved")


def _manager(db: Session, user: User) -> bool:
    # owners, admins and a solo specialist run the salon; anyone with a staff row works in it
    return get_staff_record(db, user) is None


def _marker(request: LeaveRequest) -> str:
    # closed days made by an approval carry it, so taking the approval back opens exactly those days
    return f"leave #{request.id}"


def _salon_window(db: Session, business_id: int, request: LeaveRequest) -> tuple[datetime, datetime]:
    zone = salon_zone(db.get(Business, business_id).timezone or "UTC")
    start = datetime.combine(request.date_from, datetime.min.time(), zone)
    end = datetime.combine(request.date_to + timedelta(days=1), datetime.min.time(), zone)
    return start.astimezone(timezone.utc).replace(tzinfo=None), end.astimezone(timezone.utc).replace(tzinfo=None)


def _visits_query(db: Session, request: LeaveRequest):
    start, end = _salon_window(db, request.business_id, request)
    as_item = select(VisitItem.visit_id).where(VisitItem.specialist_id == request.specialist_id)
    return db.query(Visit).filter(
        Visit.business_id == request.business_id, Visit.deleted_at.is_(None),
        or_(Visit.status.is_(None), Visit.status.notin_(("cancelled", "no_show"))),
        Visit.date_start < end, Visit.date_end > start,
        or_(Visit.specialist_id == request.specialist_id, Visit.id.in_(as_item)))


def _out(db: Session, request: LeaveRequest) -> LeaveRequestOut:
    out = LeaveRequestOut.model_validate(request)
    out.specialist_name = request.specialist.full_name if request.specialist else None
    out.decided_by_name = request.decided_by.full_name if request.decided_by else None
    if request.status in STANDING:
        out.visits_in_period = _visits_query(db, request).with_entities(func.count(Visit.id)).scalar() or 0
    return out


def _request_or_404(db: Session, user: User, business_id: int, request_id: int, locale: str) -> LeaveRequest:
    query = db.query(LeaveRequest).filter(LeaveRequest.id == request_id, LeaveRequest.business_id == business_id)
    if not _manager(db, user):
        query = query.filter(LeaveRequest.specialist_id == user.id)
    request = query.with_for_update().first()
    if request is None:
        raise HTTPException(status_code=404, detail=_("leave_not_found", locale))
    return request


def _only_managers(db: Session, user: User, locale: str) -> None:
    if not _manager(db, user):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))


@router.post("/", response_model=LeaveRequestOut, status_code=201, summary="Ask for days off")
def create_leave_request(
    payload: LeaveRequestCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    if payload.date_to < payload.date_from or (payload.date_to - payload.date_from).days >= MAX_DAYS:
        raise HTTPException(status_code=422, detail=_("leave_period_invalid", locale))
    # yesterday is allowed: the salon's day may still be "yesterday" in UTC terms
    if payload.date_from < date.today() - timedelta(days=1):
        raise HTTPException(status_code=422, detail=_("leave_in_past", locale))
    # one master's requests are serialized on their user row, so two parallel ones cannot overlap
    db.query(User.id).filter(User.id == current_user.id).with_for_update().first()
    overlap = db.query(LeaveRequest.id).filter(
        LeaveRequest.business_id == business_id, LeaveRequest.specialist_id == current_user.id,
        LeaveRequest.status.in_(STANDING),
        LeaveRequest.date_from <= payload.date_to, LeaveRequest.date_to >= payload.date_from).first()
    if overlap:
        raise HTTPException(status_code=409, detail={"code": "leave_overlap", "message": _("leave_overlap", locale)})
    request = LeaveRequest(business_id=business_id, specialist_id=current_user.id, kind=payload.kind,
                           date_from=payload.date_from, date_to=payload.date_to,
                           note=(payload.note or "").strip() or None, status="pending", created_at=utcnow())
    db.add(request)
    db.commit()
    db.refresh(request)
    return _out(db, request)


@router.get("/", response_model=list[LeaveRequestOut], summary="Leave requests: mine, or the salon's")
def list_leave_requests(
    scope: Literal["mine", "all"] = Query("mine"),
    status: Optional[LeaveStatus] = Query(None),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    query = db.query(LeaveRequest).filter(LeaveRequest.business_id == business_id)
    if scope == "all":
        _only_managers(db, current_user, locale)
    else:
        query = query.filter(LeaveRequest.specialist_id == current_user.id)
    if status:
        query = query.filter(LeaveRequest.status == status)
    rows = query.order_by(LeaveRequest.date_from.desc(), LeaveRequest.id.desc()).limit(200).all()
    return [_out(db, row) for row in rows]


@router.get("/{request_id}/visits", response_model=list[LeaveVisitOut], summary="Visits on the requested days")
def leave_request_visits(
    request_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    request = _request_or_404(db, current_user, business_id, request_id, locale)
    rows = (_visits_query(db, request).outerjoin(Client, Client.id == Visit.client_id)
            .with_entities(Visit.id, Visit.date_start, Client.full_name, Visit.status)
            .order_by(Visit.date_start).limit(500).all())
    return [LeaveVisitOut(id=r[0], date_start=r[1], client_name=r[2], status=r[3]) for r in rows]


def _close_days(db: Session, request: LeaveRequest) -> None:
    marker = _marker(request)
    day = request.date_from
    existing = {e.exception_date: e for e in db.query(ScheduleException).filter(
        ScheduleException.specialist_id == request.specialist_id,
        ScheduleException.exception_date.between(request.date_from, request.date_to)).with_for_update()}
    replaced = []
    while day <= request.date_to:
        row = existing.get(day)
        if row is not None and row.reason != marker:
            replaced.append({"date": day.isoformat(), "is_closed": bool(row.is_closed), "reason": row.reason,
                             "start_time": row.start_time.isoformat() if row.start_time else None,
                             "end_time": row.end_time.isoformat() if row.end_time else None})
        if row is None:
            db.add(ScheduleException(specialist_id=request.specialist_id, exception_date=day, is_closed=True,
                                     reason=marker))
        else:
            row.is_closed, row.start_time, row.end_time, row.reason = True, None, None, marker
        day += timedelta(days=1)
    request.replaced_days = replaced or None


def _open_days(db: Session, request: LeaveRequest) -> None:
    """Take back the closed days of an approval and give back the days it took over."""
    db.query(ScheduleException).filter(ScheduleException.specialist_id == request.specialist_id,
                                       ScheduleException.reason == _marker(request)).delete(synchronize_session=False)
    for old in request.replaced_days or []:
        db.add(ScheduleException(
            specialist_id=request.specialist_id, exception_date=date.fromisoformat(old["date"]),
            is_closed=old["is_closed"], reason=old["reason"],
            start_time=time.fromisoformat(old["start_time"]) if old["start_time"] else None,
            end_time=time.fromisoformat(old["end_time"]) if old["end_time"] else None))
    request.replaced_days = None


@router.post("/{request_id}/approve", response_model=LeaveRequestOut, summary="Approve and close the days")
def approve_leave_request(
    request_id: int,
    payload: LeaveApproveIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    request = _request_or_404(db, current_user, business_id, request_id, locale)
    _only_managers(db, current_user, locale)
    if request.status != "pending":
        raise HTTPException(status_code=409, detail=_("leave_not_pending", locale))
    visits = _visits_query(db, request).with_entities(func.count(Visit.id)).scalar() or 0
    if visits and not payload.acknowledge_visits:
        raise HTTPException(status_code=409, detail={"code": "leave_has_visits", "visits": visits,
                                                     "message": _("leave_has_visits", locale)})
    _close_days(db, request)
    request.status, request.decided_by_id, request.decided_at = "approved", current_user.id, utcnow()
    db.commit()
    db.refresh(request)
    return _out(db, request)


@router.post("/{request_id}/reject", response_model=LeaveRequestOut, summary="Reject a request")
def reject_leave_request(
    request_id: int,
    payload: LeaveRejectIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    request = _request_or_404(db, current_user, business_id, request_id, locale)
    _only_managers(db, current_user, locale)
    if request.status != "pending":
        raise HTTPException(status_code=409, detail=_("leave_not_pending", locale))
    request.status, request.decided_by_id, request.decided_at = "rejected", current_user.id, utcnow()
    request.decision_note = (payload.note or "").strip() or None
    db.commit()
    db.refresh(request)
    return _out(db, request)


@router.post("/{request_id}/cancel", response_model=LeaveRequestOut, summary="Take a request back")
def cancel_leave_request(
    request_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    """The master takes back a pending request; an approved one only a manager, and its closed days open again."""
    business_id = require_business_id(current_user, db, locale)
    request = _request_or_404(db, current_user, business_id, request_id, locale)
    if request.status not in STANDING:
        raise HTTPException(status_code=409, detail=_("leave_not_pending", locale))
    if request.status == "approved":
        _only_managers(db, current_user, locale)
        _open_days(db, request)
    request.status, request.decided_at = "cancelled", None
    db.commit()
    db.refresh(request)
    return _out(db, request)
