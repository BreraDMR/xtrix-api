"""The salons an owner works in (N3, I0) and one summary across them (R25, I2)."""
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.core.availability import salon_zone
from app.db.models.business import Business
from app.db.models.business_owner import BusinessOwner
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.user import User
from app.db.models.visit import Visit

VISIT_COUNTS = ("completed", "no_show", "cancelled")


def owned_salons(db: Session, user: User) -> list[Business]:
    """Salons the user owns or co-owns, plus the one they work in now; nobody else's."""
    if user.role != "business_owner":
        return []
    co_owned = select(BusinessOwner.business_id).where(BusinessOwner.user_id == user.id)
    return (db.query(Business)
            .filter(Business.deleted_at.is_(None),
                    or_(Business.owner_user_id == user.id, Business.id == user.business_id,
                        Business.id.in_(co_owned)))
            .order_by(Business.id).all())


def _utc_bounds(date_from: date, date_to: date, zone) -> tuple[datetime, datetime]:
    """Naive UTC start of date_from and end of date_to, both days in the salon's zone."""
    start = datetime.combine(date_from, time.min, tzinfo=zone)
    end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=zone)
    return start.astimezone(UTC).replace(tzinfo=None), end.astimezone(UTC).replace(tzinfo=None)


def _money(totals: dict[str, Decimal]) -> list[dict]:
    return [{"currency": code, "amount": str(amount.quantize(Decimal("0.01")))}
            for code, amount in sorted(totals.items())]


def _salon_numbers(db: Session, salon: Business, date_from: date, date_to: date) -> tuple[dict, dict, int]:
    start, end = _utc_bounds(date_from, date_to, salon_zone(salon.timezone or "UTC"))
    rows = (db.query(Visit.status, Visit.price, Visit.currency_snapshot)
            .filter(Visit.business_id == salon.id, Visit.deleted_at.is_(None),
                    Visit.date_start >= start, Visit.date_start < end).all())
    visits = {"total": len(rows), **{key: 0 for key in VISIT_COUNTS}}
    revenue: dict[str, Decimal] = defaultdict(Decimal)
    for status, price, currency in rows:
        if status in VISIT_COUNTS:
            visits[status] += 1
        if status == "completed" and price:
            revenue[currency or (salon.currency or "EUR")] += Decimal(str(price))
    new_clients = (db.query(func.count(ClientBusinessRelation.id))
                   .join(Client, Client.id == ClientBusinessRelation.client_id)
                   .filter(ClientBusinessRelation.business_id == salon.id, Client.deleted_at.is_(None),
                           ClientBusinessRelation.created_at >= start, ClientBusinessRelation.created_at < end)
                   .scalar() or 0)
    return visits, revenue, new_clients


def salons_summary(db: Session, user: User, date_from: date, date_to: date) -> dict:
    """Each salon of the owner for the same calendar days, counted in that salon's own time zone.

    Revenue = prices of completed visits in the visit's currency, as in the morning digest; currencies are never
    converted, the totals stay per currency.
    """
    salons, total_visits = [], {"total": 0, **{key: 0 for key in VISIT_COUNTS}}
    total_revenue: dict[str, Decimal] = defaultdict(Decimal)
    total_new = 0
    for salon in owned_salons(db, user):
        visits, revenue, new_clients = _salon_numbers(db, salon, date_from, date_to)
        salons.append({"id": salon.id, "name": salon.name, "active": salon.id == user.business_id,
                       "visits": visits, "revenue": _money(revenue), "new_clients": new_clients})
        for key, count in visits.items():
            total_visits[key] += count
        for code, amount in revenue.items():
            total_revenue[code] += amount
        total_new += new_clients
    return {"date_from": date_from, "date_to": date_to, "salons": salons,
            "totals": {"visits": total_visits, "revenue": _money(total_revenue), "new_clients": total_new}}
