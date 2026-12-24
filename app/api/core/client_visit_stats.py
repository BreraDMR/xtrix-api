"""When a client last came and how many times (W42), for the client list and its sort order.

Coming is a completed visit that has begun, as in the segments (D3); deleted visits don't count. The scope is the
salon's visits, or a solo specialist's own outside a salon - the same as the segments use.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.db.models.client import Client
from app.db.models.visit import Visit


def _came(business_id: Optional[int], specialist_id: Optional[int], now: datetime) -> list:
    where = [Visit.deleted_at.is_(None), Visit.status == "completed", Visit.date_start <= now]
    if business_id:
        where.append(Visit.business_id == business_id)
    elif specialist_id:
        where.append(Visit.specialist_id == specialist_id)
    return where


def sort_column(key: str, business_id: Optional[int], specialist_id: Optional[int]):
    """A correlated subquery to order clients by `last_visit_at` or `visits_count`; None for other keys."""
    if key not in ("last_visit_at", "visits_count") or not (business_id or specialist_id):
        return None
    value = func.max(Visit.date_start) if key == "last_visit_at" else func.count(Visit.id)
    return (select(value).where(Visit.client_id == Client.id, *_came(business_id, specialist_id, utcnow()))
            .correlate(Client).scalar_subquery())


def for_clients(db: Session, client_ids: list[int], business_id: Optional[int],
                specialist_id: Optional[int]) -> dict[int, tuple[Optional[datetime], int]]:
    """{client id: (last visit start, count)} for one page, in one grouped read; clients who never came are absent."""
    if not client_ids or not (business_id or specialist_id):
        return {}
    rows = (db.query(Visit.client_id, func.max(Visit.date_start), func.count(Visit.id))
            .filter(Visit.client_id.in_(client_ids), *_came(business_id, specialist_id, utcnow()))
            .group_by(Visit.client_id))
    return {client_id: (last, count) for client_id, last, count in rows}
