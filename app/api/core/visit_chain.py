"""Ordered services inside one visit.

The client sends only service ids (and optionally a master per item). The server snapshots
name, price, duration and buffers, lays the items out back to back from the visit start
(an item marked ``parallel`` runs together with the one before it: "four hands"),
and computes the one total stored in ``Visit.price``. Analytics, loyalty and payroll keep
reading that total, so adding item rows never doubles revenue.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Sequence

from sqlalchemy import or_, text
from sqlalchemy.orm import Session, object_session

from app.db.models.service import Service
from app.db.models.visit import Visit
from app.db.models.visit_item import VisitItem
from app.schemas.visit import VisitItemIn

MONEY = Decimal("0.01")


class ChainError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ChainLine:
    service_id: Optional[int]
    specialist_id: Optional[int]
    service_name: Optional[str]
    price: Optional[Decimal]
    duration_minutes: int
    buffer_before_minutes: int = 0
    buffer_after_minutes: int = 0
    parallel: bool = False  # starts together with the item before it, done by another master
    group: bool = False  # a group class (H5): clients share one session of the master


def layout(lines: Sequence[ChainLine]) -> list[tuple[int, int]]:
    """Minutes from the visit start to each item's start and end.

    Items run back to back; a parallel item starts with the group it joins, and the next
    ordinary item waits until the longest item of that group is done.
    """
    out: list[tuple[int, int]] = []
    group_start = group_end = 0
    for line in lines:
        if not (line.parallel and out):
            group_start = group_end
        end = group_start + max(1, line.duration_minutes)
        group_end = max(group_end, end)
        out.append((group_start, end))
    return out


def group_key(line: ChainLine, start: datetime) -> Optional[str]:
    """The session a group-class item belongs to: the service, the master and the start."""
    if not line.group:
        return None
    return f"{line.service_id}:{line.specialist_id}@{start:%Y-%m-%dT%H:%M}"


def check_parallel(lines: Sequence[ChainLine]) -> None:
    """A group of parallel items needs a different master for each of them; a group class goes alone."""
    if len(lines) > 1 and any(line.group for line in lines):
        raise ChainError("group_alone", "A group class is booked on its own, not together with other services")
    group: list[Optional[int]] = []
    for index, line in enumerate(lines):
        if line.parallel and index == 0:
            raise ChainError("parallel_first_item", "The first service can't run together with a previous one")
        if not line.parallel:
            group = []
        if line.specialist_id is not None and line.specialist_id in group:
            raise ChainError("parallel_same_master", "One master can't do two services at the same time")
        group.append(line.specialist_id)


def money(value) -> Optional[Decimal]:
    if value is None:
        return None
    return Decimal(str(value)).quantize(MONEY, rounding=ROUND_HALF_UP)


def _duration(service: Optional[Service], start: datetime, end: Optional[datetime]) -> int:
    if end is not None and end > start:
        return max(1, int(round((end - start).total_seconds() / 60)))
    if service is not None and service.duration_minutes and service.duration_minutes > 0:
        return int(service.duration_minutes)
    return 60


def service_line(service: Service, specialist_id: Optional[int]) -> ChainLine:
    if not service.duration_minutes or service.duration_minutes <= 0:
        raise ChainError("service_duration_required", "Every service needs a duration")
    return ChainLine(
        service_id=service.id,
        specialist_id=specialist_id,
        service_name=service.name,
        price=money(service.price),
        duration_minutes=int(service.duration_minutes),
        buffer_before_minutes=max(0, service.buffer_before_minutes or 0),
        buffer_after_minutes=max(0, service.buffer_after_minutes or 0),
        group=(getattr(service, "capacity", 1) or 1) > 1,
    )


def legacy_line(
    service: Optional[Service],
    specialist_id: Optional[int],
    service_name: Optional[str],
    price,
    start: datetime,
    end: Optional[datetime],
) -> ChainLine:
    """A request without items: one service, or a manual visit with no service at all."""
    return ChainLine(
        service_id=service.id if service is not None else None,
        specialist_id=specialist_id,
        service_name=(service.name if service is not None else service_name),
        price=money(price),
        duration_minutes=_duration(service, start, end),
        buffer_before_minutes=max(0, service.buffer_before_minutes or 0) if service else 0,
        buffer_after_minutes=max(0, service.buffer_after_minutes or 0) if service else 0,
    )


def lines_from_items(
    db: Session,
    items: Sequence[VisitItemIn],
    default_specialist_id: int,
) -> list[ChainLine]:
    lines = _lines_from_items(db, items, default_specialist_id)
    check_parallel(lines)
    return lines


def _lines_from_items(
    db: Session,
    items: Sequence[VisitItemIn],
    default_specialist_id: int,
) -> list[ChainLine]:
    if not items:
        raise ChainError("items_required", "A visit needs at least one service")
    ids = {item.service_id for item in items}
    services = {
        service.id: service
        for service in db.query(Service).filter(Service.id.in_(ids)).all()
    }
    lines = []
    for item in items:
        service = services.get(item.service_id)
        if service is None:
            raise ChainError("service_not_found", "The selected service was not found")
        line = service_line(service, item.specialist_id or default_specialist_id)
        lines.append(replace(line, parallel=bool(item.parallel)))
    return lines


def total_price(lines: Sequence[ChainLine]) -> Optional[Decimal]:
    prices = [line.price for line in lines if line.price is not None]
    # A step priced after consultation makes the whole total unknown. Zero is still known.
    if not prices or len(prices) != len(lines):
        return None
    return sum(prices, Decimal("0")).quantize(MONEY, rounding=ROUND_HALF_UP)


def total_minutes(lines: Sequence[ChainLine]) -> int:
    """How long the whole visit runs (parallel items don't add up)."""
    return max((end for _start, end in layout(lines)), default=0)


def build_items(start: datetime, lines: Sequence[ChainLine]) -> list[VisitItem]:
    rows: list[VisitItem] = []
    for position, (line, (offset, finish)) in enumerate(zip(lines, layout(lines))):
        rows.append(
            VisitItem(
                position=position,
                service_id=line.service_id,
                specialist_id=line.specialist_id,
                service_name=line.service_name,
                price=line.price,
                duration_minutes=max(1, line.duration_minutes),
                buffer_before_minutes=line.buffer_before_minutes,
                buffer_after_minutes=line.buffer_after_minutes,
                parallel=bool(line.parallel),
                group_key=group_key(line, start + timedelta(minutes=offset)),
                date_start=start + timedelta(minutes=offset),
                date_end=start + timedelta(minutes=finish),
            )
        )
    return rows


def item_intervals(
    start: datetime, lines: Sequence[ChainLine], with_buffers: bool = True
) -> list[tuple[Optional[int], datetime, datetime]]:
    """(specialist_id, occupied start, occupied end, group session) for conflict checks."""
    intervals = []
    for row in build_items(start, lines):
        before = timedelta(minutes=row.buffer_before_minutes) if with_buffers else timedelta()
        after = timedelta(minutes=row.buffer_after_minutes) if with_buffers else timedelta()
        intervals.append(
            (row.specialist_id, row.date_start - before, row.date_end + after, row.group_key)
        )
    return intervals


def _check_seats(session: Session, row: VisitItem, visit_id: Optional[int]) -> None:
    """A group session takes no more clients than the service has seats (under the session lock)."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": f"group:{row.group_key}"})
    seats = session.query(Service.capacity).filter(Service.id == row.service_id).scalar() or 1
    taken = (
        session.query(VisitItem.visit_id)
        .join(Visit, Visit.id == VisitItem.visit_id)
        .filter(
            VisitItem.group_key == row.group_key,
            Visit.deleted_at.is_(None),
            Visit.archived_at.is_(None),
            or_(Visit.status.is_(None), Visit.status != "cancelled"),
        )
    )
    if visit_id is not None:
        taken = taken.filter(VisitItem.visit_id != visit_id)
    if taken.distinct().count() >= seats:
        raise ChainError("group_full", "This class has no free seats left")


def spans_for(lines: Sequence[ChainLine], start: datetime):
    """(service, start, end, buffers) of each item, for the resource check (H5)."""
    return [
        (line.service_id, start + timedelta(minutes=offset), start + timedelta(minutes=finish),
         line.buffer_before_minutes, line.buffer_after_minutes)
        for line, (offset, finish) in zip(lines, layout(lines))
    ]


def apply_chain(visit: Visit, lines: Sequence[ChainLine], start: datetime, db: Optional[Session] = None) -> None:
    """Replace the visit's items and recompute every legacy field from them.

    Existing rows are updated in place instead of delete+insert: a unique
    (visit_id, position) key would otherwise collide when the ORM inserts before deleting.
    """
    check_parallel(lines)
    rows = build_items(start, lines)
    names = [line.service_name for line in lines if line.service_name]
    visit.date_start = start
    visit.date_end = max(row.date_end for row in rows)
    total = total_price(lines)
    visit.price = float(total) if total is not None else None
    visit.service_id = lines[0].service_id
    visit.service_name = " + ".join(names) if names else None
    if lines[0].specialist_id is not None:
        visit.specialist_id = lines[0].specialist_id

    existing = list(visit.items)
    # Take all masters in one order before writing any step of the chain.
    masters = {row.specialist_id for row in [*existing, *rows] if row.specialist_id is not None}
    session = object_session(visit) or db
    if session is not None:
        for master_id in sorted(masters):
            session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                            {"key": f"visit-slot:{master_id}"})
        # rooms and equipment the services take (H5), locked after the masters
        from app.api.core import resources
        with session.no_autoflush:
            if rows[0].group_key:
                _check_seats(session, rows[0], visit.id)
            if not resources.check(session, resources.spans_of(rows), masters=masters, exclude_visit_id=visit.id,
                                   group_key=rows[0].group_key):
                raise ChainError("resource_busy", "A room or device this service needs is taken at that time")
    for position, row in enumerate(rows):
        if position < len(existing):
            target = existing[position]
            target.position = position
            target.service_id = row.service_id
            target.specialist_id = row.specialist_id
            target.service_name = row.service_name
            target.price = row.price
            target.duration_minutes = row.duration_minutes
            target.buffer_before_minutes = row.buffer_before_minutes
            target.buffer_after_minutes = row.buffer_after_minutes
            target.parallel = row.parallel
            target.group_key = row.group_key
            target.date_start = row.date_start
            target.date_end = row.date_end
        else:
            visit.items.append(row)
    for extra in existing[len(rows):]:
        visit.items.remove(extra)
