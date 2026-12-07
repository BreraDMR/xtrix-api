"""Free slots of one service in a salon, by salon-local day - the online booking's rules (C10 reuses them).

One place for the public slots endpoint and the AI administrator: the same horizon, lead time, buffers,
schedules, exceptions, blocks and visits.
"""
from datetime import date

from sqlalchemy.orm import Session

from app.api.core import public_booking_service as booking_service
from app.api.core.availability import booking_window, collect_slots
from app.api.core.clock import utcnow
from app.api.crud import crud_public_booking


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
        return first, last, booking_service.any_master_slots({m: slots_for([m]) for m in master_ids}, busy,
                                                             business.timezone)
    return first, last, slots_for(master_ids)
