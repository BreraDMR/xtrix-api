"""Ready-made client segments (D3): who is new, coming back, lost, asleep by their own rhythm, without a next visit,
with a birthday this week, VIP, with a no-show, or owing money for a completed visit (R2, `debts`).

Coming means a completed visit; a planned (or in-progress) visit from now on is "the next visit". Everything is
counted inside one salon (or the solo specialist's own visits) and then narrowed to the cards the user may see.
"""
from datetime import date, datetime, timedelta
from statistics import median
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.visit import Visit

SEGMENTS = ("new", "returning", "lost", "sleeping", "no_next_visit", "birthday_week", "vip", "no_show", "debtors")

NEW_DAYS = 30            # first visit this recently
LOST_DAYS = 60           # no visit for this long (Altegio's fixed "lost", for comparison)
RHYTHM_FACTOR = 1.5      # asleep: the usual gap between visits missed by half again
RHYTHM_MIN_VISITS = 3    # two visits are one gap - not a habit yet
BIRTHDAY_DAYS = 7
VIP_TAG = "vip"


def is_sleeping(visits: list[datetime], now: datetime, planned_ahead: bool) -> bool:
    if planned_ahead or len(visits) < RHYTHM_MIN_VISITS:
        return False
    ordered = sorted(visits)
    gaps = [(later - earlier).total_seconds() for earlier, later in zip(ordered, ordered[1:])]
    usual = median(gaps)
    return usual > 0 and (now - ordered[-1]).total_seconds() > usual * RHYTHM_FACTOR


def birthday_within(birth: date, today: date, days: int) -> bool:
    for offset in range(days):
        day = today + timedelta(days=offset)
        if (birth.month, birth.day) == (day.month, day.day):
            return True
        # 29 February is celebrated on 28 February in a common year
        if (birth.month, birth.day) == (2, 29) and (day.month, day.day) == (2, 28) \
                and not _leap(day.year):
            return True
    return False


def _leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _visits(db: Session, business_id: Optional[int], specialist_id: Optional[int]):
    query = db.query(Visit.client_id, Visit.date_start, Visit.status).filter(Visit.deleted_at.is_(None))
    if business_id:
        return query.filter(Visit.business_id == business_id)
    return query.filter(Visit.specialist_id == specialist_id)


def _members(db: Session, business_id: Optional[int], specialist_id: Optional[int]) -> set[int]:
    if business_id:
        return {row[0] for row in db.query(ClientBusinessRelation.client_id)
                .filter(ClientBusinessRelation.business_id == business_id)}
    return {row[0] for row in db.query(Client.id).filter(Client.owner_id == specialist_id)}


def members_by_segment(db: Session, business_id: Optional[int], specialist_id: Optional[int],
                       now: Optional[datetime] = None, with_debts: bool = True) -> dict[str, set[int]]:
    """Every ready-made segment of the salon (or the solo specialist) at once. Debtors only `with_debts` -
    for users who may see the money; for the others the segment is empty."""
    now = now or utcnow()
    completed: dict[int, list[datetime]] = {}
    planned_ahead: set[int] = set()
    no_show: set[int] = set()
    for client_id, start, status in _visits(db, business_id, specialist_id):
        if status == "completed" and start <= now:
            completed.setdefault(client_id, []).append(start)
        elif status in ("planned", "in_progress") and start >= now:
            planned_ahead.add(client_id)
        elif status == "no_show":
            no_show.add(client_id)
    members = _members(db, business_id, specialist_id)
    result: dict[str, set[int]] = {key: set() for key in SEGMENTS}
    for client_id, starts in completed.items():
        if client_id not in members:
            continue
        first, last = min(starts), max(starts)
        if now - first <= timedelta(days=NEW_DAYS):
            result["new"].add(client_id)
        if len(starts) >= 2 and now - last <= timedelta(days=LOST_DAYS):
            result["returning"].add(client_id)
        if now - last > timedelta(days=LOST_DAYS):
            result["lost"].add(client_id)
        if is_sleeping(starts, now, client_id in planned_ahead):
            result["sleeping"].add(client_id)
        if client_id not in planned_ahead:
            result["no_next_visit"].add(client_id)
    result["no_show"] = no_show & members
    today = now.date()
    for client_id, birth in db.query(Client.id, Client.birth_date).filter(
            Client.id.in_(members), Client.birth_date.isnot(None)) if members else []:
        if birthday_within(birth, today, BIRTHDAY_DAYS):
            result["birthday_week"].add(client_id)
    if business_id:
        for client_id, tags in db.query(ClientBusinessRelation.client_id, ClientBusinessRelation.tags).filter(
                ClientBusinessRelation.business_id == business_id):
            if isinstance(tags, list) and any(str(tag).casefold() == VIP_TAG for tag in tags):
                result["vip"].add(client_id)
    if business_id and with_debts:
        from app.api.core import debts
        result["debtors"] = set(debts.client_debts(db, business_id)) & members
    return result


def narrowed(segments: dict[str, set[int]], visible: Optional[Iterable[int]]) -> dict[str, set[int]]:
    if visible is None:
        return segments
    seen = set(visible)
    return {key: ids & seen for key, ids in segments.items()}
