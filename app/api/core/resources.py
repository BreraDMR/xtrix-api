"""Resource limits (H5): how many visits may use a room or a device at the same time.

A service linked to a resource takes one unit for the time of its visit item, buffers included.
Items of one visit that follow each other in the same room are one use of it (their buffers may
touch); items that run at the same time ("four hands") take a unit each.

Writers lock the resources (after the masters, always in id order) before checking, so two
bookings can't both take the last unit.
"""
from datetime import datetime, timedelta
from typing import Callable, Iterable, Optional, Sequence

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.db.models.resource import Resource, ServiceResource
from app.db.models.visit import Visit
from app.db.models.visit_item import VisitItem

# (service_id, start, end, buffer_before_minutes, buffer_after_minutes), naive UTC
ItemSpan = tuple[Optional[int], datetime, datetime, int, int]
Block = tuple[datetime, datetime]


def needs(db: Session, service_ids: Iterable[Optional[int]]) -> dict[int, list[int]]:
    """service id -> the active resources it takes."""
    ids = {service_id for service_id in service_ids if service_id}
    if not ids:
        return {}
    rows = (
        db.query(ServiceResource.service_id, ServiceResource.resource_id)
        .join(Resource, Resource.id == ServiceResource.resource_id)
        .filter(ServiceResource.service_id.in_(ids), Resource.archived_at.is_(None))
        .all()
    )
    out: dict[int, list[int]] = {}
    for service_id, resource_id in rows:
        out.setdefault(service_id, []).append(resource_id)
    return out


def _blocks(spans: Sequence[ItemSpan]) -> list[Block]:
    """One visit's items on one resource as occupied blocks.

    An item that starts after the previous ones ended joins their block when the buffers meet;
    an item that runs alongside another one is a block of its own.
    """
    blocks: list[list] = []  # [occupied start, occupied end, raw end]
    for _service, start, end, before, after in sorted(spans, key=lambda span: (span[1], span[2])):
        occupied = (start - timedelta(minutes=max(0, before or 0)), end + timedelta(minutes=max(0, after or 0)))
        target = next((block for block in blocks if block[2] <= start and occupied[0] <= block[1]), None)
        if target is None:
            blocks.append([occupied[0], occupied[1], end])
        else:
            target[1] = max(target[1], occupied[1])
            target[2] = max(target[2], end)
    return [(block[0], block[1]) for block in blocks]


def _fits(mine: Sequence[Block], others: Sequence[Block], quantity: int) -> bool:
    everything = [*mine, *others]
    for start, end in mine:
        for point in {start} | {other for other, _end in everything if start <= other < end}:
            if sum(1 for left, right in everything if left <= point < right) > quantity:
                return False
    return True


def _used(db: Session, resource_ids: Sequence[int], start: datetime, end: datetime,
          exclude_visit_id: Optional[int] = None, group_key: Optional[str] = None) -> dict[int, list[Block]]:
    """Blocks other visits hold on each resource around [start, end).

    A group session holds its room once, however many clients it has; ``group_key`` is the
    session being joined, which already counts as ours.
    """
    if not resource_ids:
        return {}
    query = (
        db.query(ServiceResource.resource_id, VisitItem.visit_id, VisitItem.group_key, VisitItem.service_id,
                 VisitItem.date_start,
                 VisitItem.date_end, VisitItem.buffer_before_minutes, VisitItem.buffer_after_minutes)
        .join(VisitItem, VisitItem.service_id == ServiceResource.service_id)
        .join(Visit, Visit.id == VisitItem.visit_id)
        .filter(
            ServiceResource.resource_id.in_(resource_ids),
            Visit.deleted_at.is_(None),
            Visit.archived_at.is_(None),
            or_(Visit.status.is_(None), Visit.status != "cancelled"),
            # buffers are at most a few hours; a day either side is plenty
            VisitItem.date_start < end + timedelta(days=1),
            VisitItem.date_end > start - timedelta(days=1),
        )
    )
    if exclude_visit_id is not None:
        query = query.filter(VisitItem.visit_id != exclude_visit_id)
    if group_key is not None:
        query = query.filter(or_(VisitItem.group_key.is_(None), VisitItem.group_key != group_key))
    grouped: dict[tuple[int, object], list[ItemSpan]] = {}
    sessions: set[tuple[int, str]] = set()
    for resource_id, visit_id, session, service_id, item_start, item_end, before, after in query.all():
        if session is not None:
            # one block per session, not per client
            if (resource_id, session) in sessions:
                continue
            sessions.add((resource_id, session))
        grouped.setdefault((resource_id, session or visit_id), []).append(
            (service_id, item_start, item_end, before, after))
    out: dict[int, list[Block]] = {}
    for (resource_id, _visit_id), spans in grouped.items():
        out.setdefault(resource_id, []).extend(
            block for block in _blocks(spans) if block[0] < end and start < block[1]
        )
    return out


def check(db: Session, spans: Sequence[ItemSpan], *, masters: Iterable[int] = (),
          exclude_visit_id: Optional[int] = None, lock: bool = True, group_key: Optional[str] = None) -> bool:
    """Whether one visit with these items fits every resource it takes.

    Writers pass ``lock``: the visit's masters are locked first (the same keys the visit rows
    take), then the resources, both in id order - the same order everywhere, so no deadlocks.
    Read-only callers (slots, picking a master) skip the locks; the write checks again.
    """
    need = needs(db, [span[0] for span in spans])
    if not need:
        return True
    resource_ids = sorted({resource_id for ids in need.values() for resource_id in ids})
    if lock:
        keys = [f"visit-slot:{master}" for master in sorted(set(masters))]
        keys += [f"resource-slot:{resource_id}" for resource_id in resource_ids]
        for key in keys:
            db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": key})
    quantity = dict(db.query(Resource.id, Resource.quantity).filter(Resource.id.in_(resource_ids)).all())
    for resource_id in resource_ids:
        mine = _blocks([span for span in spans if resource_id in need.get(span[0], ())])
        used = _used(db, [resource_id], min(block[0] for block in mine), max(block[1] for block in mine),
                     exclude_visit_id, group_key).get(resource_id, [])
        if not _fits(mine, used, quantity.get(resource_id, 1)):
            return False
    return True


def spans_of(rows) -> list[ItemSpan]:
    """Visit item rows (or anything with the same fields) as spans."""
    return [
        (row.service_id, row.date_start, row.date_end, row.buffer_before_minutes or 0, row.buffer_after_minutes or 0)
        for row in rows
    ]


def slot_filter(db: Session, service_ids: Sequence[int], start: datetime, end: datetime
                ) -> Optional[Callable[[Sequence[ItemSpan]], bool]]:
    """For listing free slots between start and end: a read-only check, None when nothing is limited."""
    need = needs(db, service_ids)
    if not need:
        return None
    resource_ids = sorted({resource_id for ids in need.values() for resource_id in ids})
    quantity = dict(db.query(Resource.id, Resource.quantity).filter(Resource.id.in_(resource_ids)).all())
    used = _used(db, resource_ids, start, end)

    def fits(spans: Sequence[ItemSpan]) -> bool:
        for resource_id in resource_ids:
            mine = _blocks([span for span in spans if resource_id in need.get(span[0], ())])
            if mine and not _fits(mine, used.get(resource_id, []), quantity.get(resource_id, 1)):
                return False
        return True

    return fits
