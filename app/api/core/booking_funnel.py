"""R20: the online booking funnel - opened the page, picked a service, picked a time, booked.

The page reports the first three steps itself (once per page load, nothing stored in the browser);
a booking is counted here when the visit is created, so retries and tampering don't inflate it.
Rows are plain counters per salon-local day, step and link source.
"""
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.core.availability import salon_zone
from app.db.models.booking_funnel import BookingFunnelDay
from app.db.models.business import Business

PAGE_STEPS = ("opened", "service", "time")
STEPS = (*PAGE_STEPS, "booked")


def clean_source(value: Optional[str]) -> str:
    return (value or "").strip()[:100]


def count(db: Session, business: Business, step: str, source: Optional[str]) -> None:
    """Add one to today's counter. The caller commits."""
    day = datetime.now(timezone.utc).astimezone(salon_zone(business.timezone or "UTC")).date()
    statement = insert(BookingFunnelDay).values(
        business_id=business.id, day=day, step=step, source=clean_source(source), count=1,
    )
    db.execute(statement.on_conflict_do_update(
        constraint="uq_booking_funnel_day",
        set_={"count": BookingFunnelDay.count + 1},
    ))


def _empty() -> dict:
    return {step: 0 for step in STEPS}


def report(db: Session, business_id: Optional[int], date_from: Optional[date], date_to: Optional[date]) -> dict:
    if business_id is None:
        return {"days": [], "sources": [], "totals": _empty()}
    query = db.query(BookingFunnelDay.day, BookingFunnelDay.source, BookingFunnelDay.step,
                     func.sum(BookingFunnelDay.count).label("n")).filter(BookingFunnelDay.business_id == business_id)
    if date_from is not None:
        query = query.filter(BookingFunnelDay.day >= date_from)
    if date_to is not None:
        query = query.filter(BookingFunnelDay.day <= date_to)
    days: dict[date, dict] = {}
    sources: dict[str, dict] = {}
    totals = _empty()
    for day, source, step, n in query.group_by(BookingFunnelDay.day, BookingFunnelDay.source, BookingFunnelDay.step):
        if step not in totals:
            continue
        days.setdefault(day, {"day": day, **_empty()})[step] += int(n)
        sources.setdefault(source, {"source": source, **_empty()})[step] += int(n)
        totals[step] += int(n)
    return {
        "days": [days[day] for day in sorted(days)],
        # most visited links first, the direct one ("") among equals last
        "sources": sorted(sources.values(), key=lambda row: (-row["opened"], row["source"] == "", row["source"])),
        "totals": totals,
    }
