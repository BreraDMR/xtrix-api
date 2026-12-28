"""Anonymous booking endpoints plus the owner's publication switch.

The public side never takes a business id: the slug is resolved to one published business,
and every lookup below it is scoped to that business.
"""
from datetime import date, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import booking_funnel, booking_manage_access, channel_chain, notification_worker
from app.api.core import public_booking_service as booking_service
from app.api.core import service_payment_service as payments
from app.api.core.availability import (
    ChainTiming,
    booking_window,
    collect_chain_slots,
    collect_item_master_slots,
    collect_slots,
)
from app.api.core.booking_slug import normalize_slug
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.public_booking_access import manage_public_booking_business_id
from app.api.core.service_payment_provider import get_service_payment_provider
from app.api.crud import crud_public_booking
from app.api.middleware.rate_limit import (
    PUBLIC_BOOKING_CREATE_LIMIT,
    PUBLIC_BOOKING_READ_LIMIT,
    PUBLIC_BOOKING_SLOTS_LIMIT,
    limiter,
)
from app.db.models.business import Business
from app.db.models.public_booking import PublicBookingSettings
from app.db.models.user import User
from app.api.core import client_fields, notification_preferences
from app.api.core.web_analytics import public_analytics
from app.api.core.booking_slots import first_free_day, free_slots, without_busy_resources
from app.schemas.client_field import PublicClientFieldOut
from app.schemas.public_booking import (
    PublicBookingCreate,
    PublicFunnelStep,
    PublicBookingOut,
    PublicBookingSettingsOut,
    PublicBookingSettingsUpdate,
    PublicBusinessOut,
    PublicDaySlotsOut,
    PublicServiceOut,
    PublicSlotOut,
    PublicSlotsOut,
    PublicStaffOut,
)

router = APIRouter()
settings_router = APIRouter()


def _resolve_published(db: Session, slug: str, locale: str) -> tuple[PublicBookingSettings, Business]:
    """One answer for unknown and disabled links: neither reveals that the salon exists."""
    settings = crud_public_booking.get_enabled_by_slug(db, normalize_slug(slug))
    business = settings.business if settings else None
    if not settings or not business:
        raise HTTPException(status_code=404, detail=_("public_booking_unavailable", locale))
    from app.api.core.subscription_access import enforce_business_access
    enforce_business_access(db, business.id)
    return settings, business


def _settings_out(db: Session, settings: PublicBookingSettings) -> PublicBookingSettingsOut:
    has_service, has_schedule = crud_public_booking.public_booking_readiness(db, settings.business_id)
    business = settings.business
    free_day = first_free_day(db, business) if has_service and has_schedule and business else None
    return PublicBookingSettingsOut(
        first_free_day=free_day,
        guest_emails_on=notification_preferences.enabled_channel(db, settings.business_id) == "email",
        slug=settings.slug,
        is_enabled=settings.is_enabled,
        has_bookable_service=has_service,
        has_schedule=has_schedule,
        deposit_type=settings.deposit_type or "none",
        deposit_value=float(settings.deposit_value or 0),
        deposit_hold_minutes=int(settings.deposit_hold_minutes or 30),
        payments_available=get_service_payment_provider(settings.business_id, db) is not None,
    )


def _public_business(db: Session, settings: PublicBookingSettings, business: Business) -> PublicBusinessOut:
    # a policy without a working provider is not shown as a promise to the guest
    payments_available = get_service_payment_provider(business.id, db) is not None
    deposit_type = settings.deposit_type if payments_available else "none"
    return PublicBusinessOut(
        slug=settings.slug,
        name=business.name,
        business_type=business.business_type,
        address=business.address,
        phone=business.phone,
        email=business.email,
        description=business.description,
        currency=business.currency,
        timezone=business.timezone,
        deposit_type=deposit_type or "none",
        deposit_value=float(settings.deposit_value or 0) if deposit_type != "none" else 0,
        deposit_hold_minutes=int(settings.deposit_hold_minutes or 30),
        cancel_window_hours=business.cancel_window_hours if business.cancel_window_hours is not None else 24,
        fields=[PublicClientFieldOut.model_validate(field) for field in client_fields.booking_fields(db, business.id)],
        analytics=public_analytics(db, business.id),
    )


@settings_router.get("", response_model=PublicBookingSettingsOut, summary="Get the public booking link settings")
def get_public_booking_settings(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = manage_public_booking_business_id(db, current_user, locale)
    settings = crud_public_booking.get_or_create_settings(db, business_id)
    if not settings:
        raise HTTPException(status_code=404, detail=_("business_not_found", locale))
    return _settings_out(db, settings)


@settings_router.put("", response_model=PublicBookingSettingsOut, summary="Change the public booking link")
def update_public_booking_settings(
    payload: PublicBookingSettingsUpdate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = manage_public_booking_business_id(db, current_user, locale)
    settings = crud_public_booking.get_or_create_settings(db, business_id)
    if not settings:
        raise HTTPException(status_code=404, detail=_("business_not_found", locale))
    try:
        updated = crud_public_booking.update_settings(db, settings, payload)
    except crud_public_booking.PublicSlugConflict:
        raise HTTPException(status_code=409, detail=_("public_slug_taken", locale))
    except crud_public_booking.DepositPolicyInvalid:
        db.rollback()
        raise HTTPException(status_code=422, detail=_("deposit_invalid", locale))
    return _settings_out(db, updated)


@router.get("/{slug}", response_model=PublicBusinessOut, summary="Published salon card",
            responses={402: {"description": "The salon's subscription ran out. `detail.salon` keeps the name and "
                                            "contacts this card shows anyway, so the guest can reach the salon."}})
@limiter.limit(PUBLIC_BOOKING_READ_LIMIT)
def get_public_business(
    request: Request,
    slug: str,
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    try:
        settings, business = _resolve_published(db, slug, locale)
    except HTTPException as exc:
        if exc.status_code != 402:
            raise
        # Only a published, enabled link gets here: unknown and switched-off links stay a plain 404.
        published = crud_public_booking.get_enabled_by_slug(db, normalize_slug(slug))
        business = published.business
        raise HTTPException(status_code=402, detail={
            **(exc.detail if isinstance(exc.detail, dict) else {}),
            "salon": {"name": business.name, "address": business.address,
                      "phone": business.phone, "email": business.email},
        }) from exc
    return _public_business(db, settings, business)


@router.get("/{slug}/services", response_model=list[PublicServiceOut], summary="Services open for online booking")
@limiter.limit(PUBLIC_BOOKING_READ_LIMIT)
def list_public_services(
    request: Request,
    slug: str,
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    _settings, business = _resolve_published(db, slug, locale)
    return [
        PublicServiceOut(
            id=service.id,
            name=service.name,
            category=(service.category or "").strip() or None,
            description=service.description,
            duration_minutes=service.duration_minutes,
            price=service.price,
        )
        for service in crud_public_booking.list_public_services(db, business.id)
    ]


@router.get("/{slug}/staff", response_model=list[PublicStaffOut], summary="Masters of the selected service")
@limiter.limit(PUBLIC_BOOKING_READ_LIMIT)
def list_public_staff(
    request: Request,
    slug: str,
    service_id: int = Query(..., gt=0),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    _settings, business = _resolve_published(db, slug, locale)
    service = crud_public_booking.get_public_service(db, business.id, service_id)
    if not service:
        raise HTTPException(status_code=404, detail=_("public_service_unavailable", locale))
    people = crud_public_booking.list_public_staff(db, business.id, service)
    positions = crud_public_booking.staff_positions(db, [person.id for person in people])
    return [
        PublicStaffOut(
            id=person.id,
            full_name=person.full_name,
            position=positions.get(person.id),
        )
        for person in people
    ]


@router.get("/{slug}/slots", response_model=PublicSlotsOut, summary="Free slots by salon-local day")
@limiter.limit(PUBLIC_BOOKING_SLOTS_LIMIT)
def list_public_slots(
    request: Request,
    slug: str,
    service_id: int = Query(..., gt=0),
    staff_id: int | None = Query(None, gt=0),
    date_from: date = Query(...),
    date_to: date | None = Query(None),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    _settings, business = _resolve_published(db, slug, locale)
    payments.expire_stale_holds(db, business_id=business.id)
    service = crud_public_booking.get_public_service(db, business.id, service_id)
    if not service:
        raise HTTPException(status_code=404, detail=_("public_service_unavailable", locale))

    last_requested = date_to or date_from
    if last_requested < date_from or (last_requested - date_from).days > 13:
        raise HTTPException(status_code=422, detail=_("public_invalid_date_range", locale))

    people = crud_public_booking.list_public_staff(db, business.id, service)
    if staff_id is not None:
        people = [person for person in people if person.id == staff_id]
        if not people:
            raise HTTPException(status_code=404, detail=_("public_staff_unavailable", locale))
    master_ids = [person.id for person in people]

    # the endpoint's own clock, so a test can pin "now" here
    now = utcnow()
    first, last, slots = free_slots(db, business, service, people, date_from, last_requested, now=now)
    if last < first or not master_ids:
        return PublicSlotsOut(timezone=business.timezone, days=[])

    # a group class also offers the sessions already running with seats left (they hold their room)
    taken = {slot.start for slot in slots}
    slots = sorted(
        [*slots, *(slot for slot in _open_sessions(db, business, service, master_ids, first, last, now)
                   if slot.start not in taken)],
        key=lambda slot: (slot.start, slot.staff_id),
    )

    by_day: dict[date, list[PublicSlotOut]] = {first + timedelta(days=offset): [] for offset in range((last - first).days + 1)}
    for slot in slots:
        by_day[slot.day].append(PublicSlotOut(start=slot.start, staff_id=slot.staff_id))
    return PublicSlotsOut(
        timezone=business.timezone,
        days=[PublicDaySlotsOut(date=day, slots=by_day[day]) for day in sorted(by_day)],
    )


@router.get(
    "/{slug}/chain-slots",
    response_model=PublicSlotsOut,
    summary="Free slots for a chain of services",
    description=(
        "With staff_id (or neither) the whole chain goes to one master. With staff_ids each service "
        "gets its own: an id, or 0 for any master who does it; each slot then lists them in staff_ids. "
        "parallel (with staff_ids) marks items that run together with the one before them."
    ),
)
@limiter.limit(PUBLIC_BOOKING_SLOTS_LIMIT)
def list_public_chain_slots(
    request: Request,
    slug: str,
    service_ids: list[int] = Query(..., min_length=1, max_length=20),
    staff_id: int | None = Query(None, gt=0),
    staff_ids: list[int] | None = Query(None, min_length=1, max_length=20),
    parallel: list[bool] | None = Query(None, min_length=1, max_length=20),
    date_from: date = Query(...),
    date_to: date | None = Query(None),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    _settings, business = _resolve_published(db, slug, locale)
    if staff_ids is not None and (
        staff_id is not None or len(staff_ids) != len(service_ids) or any(i < 0 for i in staff_ids)
    ):
        raise HTTPException(status_code=422, detail=_("public_staff_choice", locale))
    if parallel is not None and (staff_ids is None or len(parallel) != len(staff_ids) or parallel[0]):
        raise HTTPException(status_code=422, detail=_("public_staff_choice", locale))
    payments.expire_stale_holds(db, business_id=business.id)
    services = [
        crud_public_booking.get_public_service(db, business.id, service_id)
        for service_id in service_ids
    ]
    if any(service is None for service in services):
        raise HTTPException(status_code=404, detail=_("public_service_unavailable", locale))

    last_requested = date_to or date_from
    if last_requested < date_from or (last_requested - date_from).days > 13:
        raise HTTPException(status_code=422, detail=_("public_invalid_date_range", locale))

    if staff_ids is not None:
        return _item_master_slots(db, business, services, staff_ids, parallel, date_from, last_requested, locale)

    master_sets = [
        crud_public_booking.public_service_master_ids(db, business.id, service)
        for service in services
    ]
    master_ids = set.intersection(*master_sets) if master_sets else set()
    if staff_id is not None:
        master_ids &= {staff_id}
        if not master_ids:
            raise HTTPException(status_code=404, detail=_("public_staff_unavailable", locale))
    if not master_ids:
        return PublicSlotsOut(timezone=business.timezone, days=[])

    now = utcnow()
    first, last, _today = booking_window(
        date_from,
        last_requested,
        business.timezone,
        business.booking_horizon_days,
        now=now,
    )
    if last < first:
        return PublicSlotsOut(timezone=business.timezone, days=[])

    schedules, exceptions, blocks, busy = crud_public_booking.availability_sources(
        db, sorted(master_ids), first, last, business.timezone
    )
    timings = [
        ChainTiming(
            duration_minutes=service.duration_minutes,
            buffer_before_minutes=service.buffer_before_minutes or 0,
            buffer_after_minutes=service.buffer_after_minutes or 0,
        )
        for service in services
    ]
    slots = collect_chain_slots(
        date_from=first,
        date_to=last,
        timezone_name=business.timezone,
        horizon_days=business.booking_horizon_days,
        lead_time_minutes=business.booking_lead_time_minutes,
        timings=timings,
        master_ids=sorted(master_ids),
        schedules=schedules,
        exceptions=exceptions,
        blocks=blocks,
        busy=busy,
        now=now,
    )
    slots = without_busy_resources(db, services, timings, slots, first, last)

    by_day: dict[date, list[PublicSlotOut]] = {
        first + timedelta(days=offset): []
        for offset in range((last - first).days + 1)
    }
    for slot in slots:
        by_day[slot.day].append(PublicSlotOut(start=slot.start, staff_id=slot.staff_id))
    return PublicSlotsOut(
        timezone=business.timezone,
        days=[PublicDaySlotsOut(date=day, slots=by_day[day]) for day in sorted(by_day)],
    )


def _item_master_slots(db, business, services, staff_ids, parallel, date_from, date_to, locale) -> PublicSlotsOut:
    """A chain where each service has its own master (or any): every item is checked on its own."""
    try:
        item_masters = booking_service.item_candidates(db, business.id, services, staff_ids)
    except booking_service.StaffUnavailable:
        raise HTTPException(status_code=404, detail=_("public_staff_unavailable", locale))
    now = utcnow()
    first, last, _today = booking_window(
        date_from, date_to, business.timezone, business.booking_horizon_days, now=now,
    )
    if last < first or not all(item_masters):
        return PublicSlotsOut(timezone=business.timezone, days=[])
    schedules, exceptions, blocks, busy = crud_public_booking.availability_sources(
        db, sorted({staff_id for ids in item_masters for staff_id in ids}), first, last, business.timezone
    )
    slots = collect_item_master_slots(
        date_from=first,
        date_to=last,
        timezone_name=business.timezone,
        horizon_days=business.booking_horizon_days,
        lead_time_minutes=business.booking_lead_time_minutes,
        timings=booking_service.chain_timings(services, parallel),
        item_masters=item_masters,
        schedules=schedules,
        exceptions=exceptions,
        blocks=blocks,
        busy=busy,
        now=now,
        choose=lambda ids, day: booking_service.least_loaded(ids, busy, day, business.timezone),
    )
    slots = without_busy_resources(db, services, booking_service.chain_timings(services, parallel), slots, first, last)
    by_day: dict[date, list[PublicSlotOut]] = {
        first + timedelta(days=offset): [] for offset in range((last - first).days + 1)
    }
    for slot in slots:
        by_day[slot.day].append(PublicSlotOut(start=slot.start, staff_id=slot.staff_id, staff_ids=list(slot.staff_ids)))
    return PublicSlotsOut(
        timezone=business.timezone,
        days=[PublicDaySlotsOut(date=day, slots=by_day[day]) for day in sorted(by_day)],
    )


def _open_sessions(db: Session, business, service, master_ids, first: date, last: date, now) -> list:
    """Group sessions of this service between first and last that still have seats (H5)."""
    seats = service.capacity or 1
    if seats <= 1 or not master_ids:
        return []
    from datetime import datetime, time as day_time, timezone as tz

    from sqlalchemy import func, or_

    from app.api.core.availability import AvailableSlot, salon_zone
    from app.db.models.visit import Visit
    from app.db.models.visit_item import VisitItem

    zone = salon_zone(business.timezone)
    window_start = datetime.combine(first, day_time.min, tzinfo=zone).astimezone(tz.utc).replace(tzinfo=None)
    window_end = datetime.combine(last + timedelta(days=1), day_time.min, tzinfo=zone).astimezone(tz.utc).replace(tzinfo=None)
    current = now.astimezone(tz.utc).replace(tzinfo=None) if now.tzinfo else now
    earliest = max(window_start, current + timedelta(minutes=max(0, business.booking_lead_time_minutes or 0)))
    rows = (
        db.query(VisitItem.specialist_id, VisitItem.date_start, func.count(func.distinct(VisitItem.visit_id)))
        .join(Visit, Visit.id == VisitItem.visit_id)
        .filter(
            VisitItem.service_id == service.id,
            VisitItem.group_key.isnot(None),
            VisitItem.specialist_id.in_(master_ids),
            Visit.deleted_at.is_(None),
            Visit.archived_at.is_(None),
            or_(Visit.status.is_(None), Visit.status != "cancelled"),
            VisitItem.date_start >= earliest,
            VisitItem.date_start < window_end,
        )
        .group_by(VisitItem.specialist_id, VisitItem.date_start)
        .all()
    )
    return [
        AvailableSlot(day=start.replace(tzinfo=tz.utc).astimezone(zone).date(), start=start, staff_id=staff_id)
        for staff_id, start, count in rows
        if count < seats
    ]


@router.post("/{slug}/funnel", status_code=204, summary="Count a step on the booking page (R20)")
@limiter.limit(PUBLIC_BOOKING_READ_LIMIT)
def count_funnel_step(
    request: Request,
    slug: str,
    payload: PublicFunnelStep,
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    """A counter only: nothing about the visitor is read or kept."""
    _settings, business = _resolve_published(db, slug, locale)
    booking_funnel.count(db, business, payload.step, payload.source)
    db.commit()
    return Response(status_code=204)


@router.post(
    "/{slug}/bookings",
    response_model=PublicBookingOut,
    summary="Book an available slot",
    description=(
        "Stores the visit as planned and queues the guest's confirmation through the salon's notification "
        "channel. When the salon asks for a deposit, the answer carries the checkout, the slot is held until "
        "it expires, and the confirmation goes out only once the deposit clears."
    ),
)
@limiter.limit(PUBLIC_BOOKING_CREATE_LIMIT)
def create_public_booking(
    request: Request,
    slug: str,
    payload: PublicBookingCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    _settings, business = _resolve_published(db, slug, locale)
    # the salon's booking fields are checked before anything is booked
    try:
        answers = client_fields.check_booking_answers(client_fields.booking_fields(db, business.id), payload.fields)
    except client_fields.FieldValueError as exc:
        raise HTTPException(status_code=422, detail=_(exc.code, locale)) from exc
    try:
        visit = booking_service.submit_booking(db, business, payload, locale)
        # the guest is waiting for the confirmation; the worker retries whatever fails here
        created = f"visit:{visit.id}:created"
        background_tasks.add_task(notification_worker.deliver_detached,
                                  [created, *(created + channel_chain.MARK + c for c in channel_chain.CHANNELS)])
    except booking_service.ServiceUnavailable:
        raise HTTPException(status_code=404, detail=_("public_service_unavailable", locale))
    except booking_service.StaffUnavailable:
        raise HTTPException(status_code=404, detail=_("public_staff_unavailable", locale))
    except booking_service.RequestIdConflict:
        raise HTTPException(status_code=409, detail={"code": "booking_request_conflict", "message": _("public_booking_request_conflict", locale)})
    except booking_service.SlotUnavailable:
        raise HTTPException(status_code=409, detail={"code": "slot_unavailable", "message": _("public_slot_unavailable", locale)})
    except booking_service.RequestInProgress:
        raise HTTPException(status_code=409, detail={"code": "booking_in_progress", "message": _("public_booking_in_progress", locale)})
    except booking_service.ClientBookingBlocked:
        raise HTTPException(status_code=403, detail={
            "code": "public_booking_client_blocked", "message": _("public_booking_client_blocked", locale)})
    except payments.PaymentUnavailable:
        db.rollback()
        raise HTTPException(status_code=502, detail=_("public_payment_unavailable", locale))

    if answers and visit.client_id:
        client_fields.fill_empty(db, visit.client_id, answers)
        db.commit()
    manage_token, _token = booking_manage_access.issue_token(db, visit)
    return booking_service.public_booking_out(db, business, visit, manage_token)
