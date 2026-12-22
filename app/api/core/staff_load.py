"""How much of their working time the salon's masters are booked (R10).

Working time: the weekly schedule and its day exceptions (as online booking reads them) minus blocked time,
which is how breaks are kept. Booked time: the master's visits and chain items with their buffers, not cancelled;
overlaps count once. Booked time outside working time is reported apart, so a master without a schedule shows
their bookings without a made-up percentage. Hours and weekdays are the salon's local ones.
"""
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

from sqlalchemy.orm import Session

from app.api.core.availability import _utc_window, _windows_for_day, salon_zone
from app.api.crud import crud_public_booking
from app.db.models.user import User

Interval = tuple[datetime, datetime]


def _merge(intervals: list[Interval]) -> list[Interval]:
    merged: list[Interval] = []
    for start, end in sorted(i for i in intervals if i[1] > i[0]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _subtract(intervals: list[Interval], cuts: list[Interval]) -> list[Interval]:
    result = []
    for start, end in intervals:
        pieces = [(start, end)]
        for cut_start, cut_end in cuts:
            next_pieces = []
            for left, right in pieces:
                if cut_end <= left or cut_start >= right:
                    next_pieces.append((left, right))
                    continue
                if cut_start > left:
                    next_pieces.append((left, cut_start))
                if cut_end < right:
                    next_pieces.append((cut_end, right))
            pieces = next_pieces
        result.extend(pieces)
    return result


def _intersect(a: list[Interval], b: list[Interval]) -> list[Interval]:
    result = []
    for a_start, a_end in a:
        for b_start, b_end in b:
            left, right = max(a_start, b_start), min(a_end, b_end)
            if right > left:
                result.append((left, right))
    return result


def _clip(intervals: list[Interval], start: datetime, end: datetime) -> list[Interval]:
    return [(max(s, start), min(e, end)) for s, e in intervals if min(e, end) > max(s, start)]


def _minutes(intervals: list[Interval]) -> float:
    return sum((end - start).total_seconds() for start, end in intervals) / 60


def _spread(intervals: list[Interval], zone, add) -> None:
    """Split UTC intervals into the salon's local hours; add(weekday, hour, minutes) for each piece."""
    for start, end in intervals:
        cursor = start
        while cursor < end:
            local = cursor.replace(tzinfo=UTC).astimezone(zone)
            next_hour = (local.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).astimezone(UTC)
            step_end = min(end, next_hour.replace(tzinfo=None))
            add(local.weekday(), local.hour, (step_end - cursor).total_seconds() / 60)
            cursor = step_end


def staff_load(db: Session, business_id: int, timezone_name: str, date_from: date, date_to: date) -> list[dict]:
    zone = salon_zone(timezone_name)
    master_ids = sorted(crud_public_booking.business_specialist_ids(db, business_id))
    schedules, exceptions, blocks, busy = crud_public_booking.availability_sources(
        db, master_ids, date_from, date_to, timezone_name)
    period_start = datetime.combine(date_from, datetime.min.time(), tzinfo=zone).astimezone(UTC).replace(tzinfo=None)
    period_end = datetime.combine(date_to + timedelta(days=1), datetime.min.time(), tzinfo=zone).astimezone(
        UTC).replace(tzinfo=None)
    names = dict(db.query(User.id, User.full_name).filter(User.id.in_(master_ids)).all()) if master_ids else {}
    report = []
    for master_id in master_ids:
        working: list[Interval] = []
        day = date_from
        while day <= date_to:
            for start, end in _windows_for_day(master_id, day, schedules, exceptions):
                working.extend(_utc_window(day, start, end, zone))
            day += timedelta(days=1)
        available = _subtract(_merge(working), _merge(blocks.get(master_id, [])))
        booked_all = _clip(_merge(busy.get(master_id, [])), period_start, period_end)
        booked = _intersect(booked_all, available)
        outside = _minutes(booked_all) - _minutes(booked)
        by_day: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
        by_hour: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])

        def add(index):
            def _add(weekday, hour, minutes):
                by_day[weekday][index] += minutes
                by_hour[hour][index] += minutes
            return _add

        _spread(available, zone, add(0))
        _spread(booked, zone, add(1))
        total_available, total_booked = _minutes(available), _minutes(booked)
        report.append({
            "specialist_id": master_id,
            "name": names.get(master_id),
            "available_minutes": round(total_available),
            "booked_minutes": round(total_booked),
            "outside_minutes": round(outside),
            "load_percent": round(100 * total_booked / total_available, 1) if total_available else None,
            "by_weekday": [{"weekday": weekday, "available_minutes": round(by_day[weekday][0]),
                            "booked_minutes": round(by_day[weekday][1])} for weekday in range(7)],
            "by_hour": [{"hour": hour, "available_minutes": round(by_hour[hour][0]),
                         "booked_minutes": round(by_hour[hour][1])} for hour in range(24)],
        })
    return report
