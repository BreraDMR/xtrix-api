"""XT-1199: the free starts a guest may move their own booked visit to.

The booked chain keeps its sold durations, buffers, masters and "four hands" items; the visit itself is left
out of the occupancy, so its own time shows as free. Group classes move through the salon (no starts here).
"""
from datetime import date, timedelta
from types import SimpleNamespace

from sqlalchemy.orm import Session

from app.api.core import availability
from app.api.core.availability import ChainTiming, booking_window, collect_item_master_slots
from app.api.core.booking_slots import without_busy_resources
from app.api.crud import crud_public_booking, crud_visit
from app.schemas.public_booking import PublicDaySlotsOut, PublicSlotOut, PublicSlotsOut

MAX_DAYS = 14


def free_starts(db: Session, business, visit, date_from: date, date_to: date) -> PublicSlotsOut:
    lines = crud_visit.existing_lines(visit)
    empty = PublicSlotsOut(timezone=business.timezone, days=[])
    if any(line.group for line in lines) or any(line.specialist_id is None for line in lines):
        return empty
    now = availability.utcnow()
    first, last, _today = booking_window(date_from, date_to, business.timezone, business.booking_horizon_days, now=now)
    if last < first:
        return empty
    masters = sorted({line.specialist_id for line in lines})
    schedules, exceptions, blocks, busy = crud_public_booking.availability_sources(
        db, masters, first, last, business.timezone, exclude_visit_id=visit.id)
    timings = [ChainTiming(line.duration_minutes, line.buffer_before_minutes, line.buffer_after_minutes,
                           bool(line.parallel) and index > 0) for index, line in enumerate(lines)]
    slots = collect_item_master_slots(
        date_from=first, date_to=last, timezone_name=business.timezone,
        horizon_days=business.booking_horizon_days, lead_time_minutes=business.booking_lead_time_minutes,
        timings=timings, item_masters=[[line.specialist_id] for line in lines],
        schedules=schedules, exceptions=exceptions, blocks=blocks, busy=busy, now=now,
    )
    services = [SimpleNamespace(id=line.service_id) for line in lines]
    if all(line.service_id for line in lines):
        slots = without_busy_resources(db, services, timings, slots, first, last)
    by_day = {first + timedelta(days=offset): [] for offset in range((last - first).days + 1)}
    for slot in slots:
        by_day[slot.day].append(PublicSlotOut(start=slot.start, staff_id=slot.staff_id))
    return PublicSlotsOut(timezone=business.timezone,
                          days=[PublicDaySlotsOut(date=day, slots=by_day[day]) for day in sorted(by_day)])


def valid_range(date_from: date, date_to: date | None) -> date | None:
    """The last day asked for, None when the range is backwards or longer than two weeks."""
    last = date_to or date_from
    return None if last < date_from or (last - date_from).days >= MAX_DAYS else last
