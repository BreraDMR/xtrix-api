"""Guest-side booking actions selected by a bearer token.

The token always travels in a header, never in the path, so access logs don't keep
a usable management link. The visit and the business are taken from the token; the
response leaves out staff notes, medical data and anyone else's contacts.
"""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from sqlalchemy.orm import Session, object_session

from app.api import deps
from app.api.core import booking_manage_access, booking_manage_policy, notification_events, released_slots, salon_telegram, spd_payment
from app.api.core.released_slot_queue import enqueue_slots
from app.api.core import public_booking_service as booking_service
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.crud import crud_public_booking, crud_visit
from app.api.core.visit_chain import ChainError, apply_chain
from app.api.core.visit_event_keys import cancellation_event_key
from app.api.middleware.rate_limit import (
    PUBLIC_BOOKING_MANAGE_ACTION_LIMIT,
    PUBLIC_BOOKING_MANAGE_LIMIT,
    limiter,
)
from app.db.models.booking_manage_token import BookingManageToken
from app.db.models.user import User
from app.db.models.visit import Visit
from app.db.models.visit_event import VisitEvent
from app.schemas.public_booking import PublicBankPaymentOut, PublicBookingManageOut, PublicBookingRescheduleIn, PublicSlotsOut, PublicTelegramLinkOut

router = APIRouter()


def _resolve(
    db: Session,
    raw_token: Optional[str],
    locale: str,
    action: Optional[str] = None,
) -> tuple[BookingManageToken, Visit]:
    try:
        return booking_manage_access.resolve_token(db, raw_token, action)
    except booking_manage_access.BookingManageTokenInvalid:
        raise HTTPException(status_code=404, detail=_("booking_manage_link_unavailable", locale))
    except HTTPException as exc:
        if exc.status_code != 402:
            raise
        # XT-1166: the salon's subscription is paused - tell the guest in their words, keep the salon's contacts
        # and (when only reading) the booking itself, never the owner's billing text
        _token, visit = booking_manage_access.resolve_token(db, raw_token, action, enforce_access=False)
        business = visit.business
        detail = {**(exc.detail if isinstance(exc.detail, dict) else {}),
                  "message": _("booking_manage_salon_paused", locale),
                  "salon": {"name": business.name, "address": business.address,
                            "phone": business.phone, "email": business.email}}
        if action is None:
            staff = visit.specialist
            detail["booking"] = {
                "booking_id": visit.id, "service_name": visit.service_name or "",
                "staff_name": staff.full_name if staff else "", "status": visit.status or "planned",
                "start": visit.date_start.isoformat() + "Z",
                "end": (visit.date_end or visit.date_start + timedelta(minutes=60)).isoformat() + "Z",
                "timezone": business.timezone,
            }
        raise HTTPException(status_code=402, detail=detail) from None


def _takes_changes(db: Session, business_id: int) -> bool:
    """A read-only salon (the subscription just ran out) shows the booking but takes no online changes."""
    from app.api.core.subscription_access import enforce_business_access
    try:
        enforce_business_access(db, business_id, write=True)
    except HTTPException:
        return False
    return True


def _summary(token: BookingManageToken, visit: Visit) -> PublicBookingManageOut:
    business = visit.business
    staff = visit.specialist
    return PublicBookingManageOut(
        booking_id=visit.id,
        business_name=business.name,
        business_phone=business.phone,
        business_address=business.address,
        service_name=visit.service_name or "",
        staff_name=staff.full_name if staff else "",
        start=visit.date_start,
        end=visit.date_end or visit.date_start + timedelta(minutes=60),
        timezone=business.timezone,
        status=visit.status or "planned",
        price=visit.price,
        currency=visit.currency_snapshot,
        token_expires_at=token.expires_at,
        confirmed_at=visit.client_confirmed_at,
        telegram_available=salon_telegram.working_bot(object_session(visit), visit.business_id) is not None,
        cancel_window_hours=business.cancel_window_hours,
        bank_payment=_bank_payment(visit),
    )


def _bank_payment(visit: Visit) -> Optional[PublicBankPaymentOut]:
    payment = spd_payment.for_visit(object_session(visit), visit)
    if payment is None:
        return None
    return PublicBankPaymentOut(iban=payment.iban, amount=payment.amount, currency=payment.currency,
                                variable_symbol=payment.variable_symbol, spd=payment.spd,
                                qr_format=payment.qr_format,
                                qr_png_base64=payment.qr_png_base64())


def _locked_visit(db: Session, token: BookingManageToken, visit_id: int, locale: str) -> Visit:
    visit = (
        db.query(Visit)
        .filter(Visit.id == visit_id, Visit.deleted_at.is_(None))
        .with_for_update()
        .populate_existing()
        .first()
    )
    if not visit or visit.business_id != token.business_id:
        raise HTTPException(status_code=404, detail=_("booking_manage_link_unavailable", locale))
    return visit


@router.get("", response_model=PublicBookingManageOut, summary="Read a booking by its guest token")
@limiter.limit(PUBLIC_BOOKING_MANAGE_LIMIT)
def get_managed_booking(
    request: Request,
    x_booking_token: Optional[str] = Header(None, alias="X-Booking-Token"),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    token, visit = _resolve(db, x_booking_token, locale)
    summary = _summary(token, visit)
    summary.changes_available = _takes_changes(db, visit.business_id)
    return summary


@router.get("/reschedule-slots", response_model=PublicSlotsOut,
            summary="Free starts this booking can move to (XT-1199), by salon-local day, two weeks at most")
@limiter.limit(PUBLIC_BOOKING_MANAGE_LIMIT)
def get_reschedule_slots(
    request: Request,
    date_from: date = Query(...),
    date_to: Optional[date] = Query(None),
    x_booking_token: Optional[str] = Header(None, alias="X-Booking-Token"),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core import reschedule_slots
    last = reschedule_slots.valid_range(date_from, date_to)
    if last is None:
        raise HTTPException(status_code=422, detail=_("public_invalid_date_range", locale))
    _token, visit = _resolve(db, x_booking_token, locale, action="reschedule")
    if booking_manage_policy.reschedule_block_reason(
            visit, window_hours=visit.business.cancel_window_hours if visit.business else None):
        return PublicSlotsOut(timezone=visit.business.timezone, days=[])
    return reschedule_slots.free_starts(db, visit.business, visit, date_from, last)


@router.post(
    "/confirm",
    response_model=PublicBookingManageOut,
    summary="Confirm a booking by its guest token",
    description="Repeating the call keeps the first confirmation and returns the same booking.",
)
@limiter.limit(PUBLIC_BOOKING_MANAGE_ACTION_LIMIT)
def confirm_managed_booking(
    request: Request,
    x_booking_token: Optional[str] = Header(None, alias="X-Booking-Token"),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    token, visit = _resolve(db, x_booking_token, locale, action="confirm")
    visit = _locked_visit(db, token, visit.id, locale)

    reason = booking_manage_policy.confirmation_block_reason(visit)
    if reason:
        raise HTTPException(status_code=409, detail=_(reason, locale))

    if visit.client_confirmed_at is None:
        visit.client_confirmed_at = utcnow()
        db.commit()
        db.refresh(visit)
    return _summary(token, visit)


@router.post(
    "/reschedule",
    response_model=PublicBookingManageOut,
    summary="Move a booking to another available slot",
    description=(
        "The visit keeps its service and master. The target is checked against the same "
        "availability rules as public booking while both rows are locked; on a conflict "
        "the old time stays unchanged. Repeating the request for the time already stored "
        "returns the booking without a second move or event."
    ),
)
@limiter.limit(PUBLIC_BOOKING_MANAGE_ACTION_LIMIT)
def reschedule_managed_booking(
    request: Request,
    payload: PublicBookingRescheduleIn,
    x_booking_token: Optional[str] = Header(None, alias="X-Booking-Token"),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    token, visit = _resolve(db, x_booking_token, locale, action="reschedule")
    from app.api.core.crm_metering import enforce_visit_quota
    enforce_visit_quota(db, visit.business_id, visit.specialist_id, payload.start, visit.status, exclude_id=visit.id)
    visit = _locked_visit(db, token, visit.id, locale)

    reason = booking_manage_policy.reschedule_block_reason(
        visit, window_hours=visit.business.cancel_window_hours if visit.business else None)
    if reason:
        raise HTTPException(status_code=409, detail=_(reason, locale))

    new_start = payload.start
    if new_start == visit.date_start:
        return _summary(token, visit)

    lines = crud_visit.existing_lines(visit)
    for line in lines:
        service = crud_public_booking.get_public_service(db, visit.business_id, line.service_id) if line.service_id else None
        if not service or line.specialist_id not in crud_public_booking.public_service_master_ids(db, visit.business_id, service):
            raise HTTPException(status_code=409, detail=_("booking_reschedule_unavailable", locale))

    # Lock every master in a stable order, just as public booking locks its master.
    master_ids = sorted({line.specialist_id for line in lines})
    staff = (db.query(User).filter(User.id.in_(master_ids), User.deleted_at.is_(None),
                                  User.archived_at.is_(None)).order_by(User.id).with_for_update().all())
    if len(staff) != len(master_ids):
        raise HTTPException(status_code=409, detail=_("booking_reschedule_unavailable", locale))
    # XT-1164: the guest hears why - too soon, too far ahead, outside the working hours or already booked
    refusal = booking_service.snapshot_chain_refusal(db, visit.business, lines, new_start, exclude_visit_id=visit.id)
    if refusal:
        raise HTTPException(status_code=409, detail={"code": refusal, "message": _(refusal, locale)})

    previous_start = visit.date_start
    released = released_slots.visit_slots(visit)
    release_event_key = (
        f"visit:{visit.id}:rescheduled:{previous_start.isoformat()}>{new_start.isoformat()}:{utcnow().isoformat()}"
    )
    try:
        apply_chain(visit, lines, new_start)
    except ChainError:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "slot_unavailable", "message": _("public_slot_unavailable", locale)})
    db.add(
        VisitEvent(
            business_id=visit.business_id,
            visit_id=visit.id,
            event_type="rescheduled",
            actor="client",
            event_key=release_event_key,
        )
    )
    notification_events.queue_booking_changed(db, visit.business, visit)
    enqueue_slots(db, visit.business_id, released, event_key=release_event_key)
    db.commit()
    db.refresh(visit)
    released_slots.match_quietly(db, visit.business, released)

    try:
        from app.api.core.redis_client import invalidate_visit

        invalidate_visit(visit.id)
    except Exception:
        pass
    return _summary(token, visit)


@router.post(
    "/cancel",
    response_model=PublicBookingManageOut,
    summary="Cancel a booking by its guest token",
    description=(
        "Cancelling twice returns the already cancelled booking without a second event; "
        "the status change and the visit event are committed together."
    ),
)
@limiter.limit(PUBLIC_BOOKING_MANAGE_ACTION_LIMIT)
def cancel_managed_booking(
    request: Request,
    x_booking_token: Optional[str] = Header(None, alias="X-Booking-Token"),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    token, visit = _resolve(db, x_booking_token, locale, action="cancel")
    visit = _locked_visit(db, token, visit.id, locale)

    if visit.status != "cancelled":
        reason = booking_manage_policy.cancellation_block_reason(
            visit, window_hours=visit.business.cancel_window_hours if visit.business else None)
        if reason:
            raise HTTPException(status_code=409, detail=_(reason, locale))
        released = released_slots.visit_slots(visit)
        from app.api.core import attendance
        from app.api.core.clock import utcnow
        # guests can't cancel inside the fixed online cutoff, but a salon window can be wider
        visit.late_cancel = attendance.is_late_cancel(
            visit.business.late_cancel_window_hours if visit.business else 0, visit.date_start, utcnow())
        visit.status = "cancelled"
        from app.api.core import service_payment_service as payments

        payments.mark_attempt_cancelled(db, visit)
        event_key = cancellation_event_key(visit.id)
        db.add(
            VisitEvent(
                business_id=visit.business_id,
                visit_id=visit.id,
                event_type="cancelled",
                actor="client",
                event_key=event_key,
            )
        )
        notification_events.queue_booking_cancelled(db, visit.business, visit, event_key=event_key)
        enqueue_slots(db, visit.business_id, released, event_key=event_key)
        db.commit()
        db.refresh(visit)
        released_slots.match_quietly(db, visit.business, released)
    return _summary(token, visit)


@router.post(
    "/telegram",
    response_model=PublicTelegramLinkOut,
    summary="A one-time link that ties the guest's Telegram chat to the salon's bot",
)
@limiter.limit(PUBLIC_BOOKING_MANAGE_ACTION_LIMIT)
def telegram_link_for_booking(
    request: Request,
    x_booking_token: Optional[str] = Header(None, alias="X-Booking-Token"),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    token, visit = _resolve(db, x_booking_token, locale)
    url = salon_telegram.start_link(db, visit.business_id, visit.client_id) if visit.client_id else None
    if url is None:
        raise HTTPException(status_code=404, detail=_("salon_telegram_unavailable", locale))
    db.commit()
    return PublicTelegramLinkOut(url=url)
