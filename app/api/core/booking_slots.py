"""Free slots of one service in a salon, by salon-local day - the online booking's rules (C10 reuses them).

One place for the public slots endpoint and the AI administrator: the same horizon, lead time, buffers,
schedules, exceptions, blocks, visits and busy rooms or devices.
"""
from datetime import date, datetime, time as day_time, timedelta

from sqlalchemy.orm import Session

from app.api.core import public_booking_service as booking_service, resources
from app.api.core.availability import ChainTiming, booking_window, collect_slots, timing_offsets
from app.api.core.clock import utcnow
from app.api.crud import crud_public_booking


def without_busy_resources(db: Session, services, timings, slots, first: date, last: date):
    """Drop starts where a room or device the services take is full (H5)."""
    fits = resources.slot_filter(
        db, [service.id for service in services],
        datetime.combine(first - timedelta(days=1), day_time.min), datetime.combine(last + timedelta(days=2), day_time.min),
    )
    if fits is None:
        return slots
    offsets = timing_offsets(timings)
    return [
        slot for slot in slots
        if fits([
            (service.id, slot.start + timedelta(minutes=offset), slot.start + timedelta(minutes=finish),
             timing.buffer_before_minutes, timing.buffer_after_minutes)
            for service, timing, (offset, finish) in zip(services, timings, offsets)
        ])
    ]


def free_slots(db: Session, business, service, people, date_from: date, date_to: date, now=None):
    """Free slots of the service with these masters; with several and no master chosen - "any master"."""
    now = now or utcnow()
    master_ids = [person.id for person in people]
    first, last, _today = booking_window(date_from, date_to, business.timezone, business.booking_horizon_days, now=now)
    if last < first or not master_ids:
        return first, last, []
    schedules, exceptions, blocks, busy = crud_public_booking.availability_sources(
        db, master_ids, first, last, business.timezone)

    def slots_for(ids):
        return collect_slots(
            date_from=first, date_to=last, timezone_name=business.timezone,
            horizon_days=business.booking_horizon_days, lead_time_minutes=business.booking_lead_time_minutes,
            duration_minutes=service.duration_minutes, buffer_before_minutes=service.buffer_before_minutes or 0,
            buffer_after_minutes=service.buffer_after_minutes or 0, master_ids=ids, schedules=schedules,
            exceptions=exceptions, blocks=blocks, busy=busy, now=now,
        )

    if len(master_ids) > 1:
        # "any master": every time someone is free, shown with the master the booking would get
        slots = booking_service.any_master_slots({m: slots_for([m]) for m in master_ids}, busy, business.timezone)
    else:
        slots = slots_for(master_ids)
    timing = ChainTiming(service.duration_minutes, service.buffer_before_minutes or 0, service.buffer_after_minutes or 0)
    return first, last, without_busy_resources(db, [service], [timing], slots, first, last)


READINESS_DAYS = 14  # the widest range the public slots answer in one call
READINESS_SERVICES = 20  # the shortest services; a salon with none free among them is not ready in practice


def first_free_day(db: Session, business, now=None) -> date | None:
    """The first salon day in the next two weeks when a guest could book some public service.

    The same rules as the public slots (horizon, lead time, buffers, schedules, exceptions,
    blocks, visits, busy rooms), service by service from the shortest, so the link's readiness
    means "a guest sees a free time", not only "a service and a schedule exist".
    """
    now = now or utcnow()
    services = sorted(
        crud_public_booking.list_public_services(db, business.id),
        key=lambda service: (service.duration_minutes or 0, service.id),
    )[:READINESS_SERVICES]
    _first, _last, today = booking_window(date.min, date.max, business.timezone, 0, now=now)
    best: date | None = None
    for service in services:
        people = crud_public_booking.list_public_staff(db, business.id, service)
        if not people:
            continue
        last = today + timedelta(days=READINESS_DAYS - 1) if best is None else best - timedelta(days=1)
        if last < today:
            break
        _f, _l, slots = free_slots(db, business, service, people, today, last, now=now)
        if slots:
            day = min(slot.day for slot in slots)
            best = day if best is None else min(best, day)
    return best
