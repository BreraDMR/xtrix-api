"""Who owes the salon money (R2, Damir 22.12): a completed visit that is not fully paid.

What is owed on a visit is the settlement projection's `outstanding` (`visit_settlement_projection.read_settlement`):
the price after discounts and bonuses, minus gift coverage and what was paid, in the visit's currency. A visit marked
paid (cash, card, transfer, other) counts as paid in full - the mark has no amount - unless receipts were written
down for it: then they say how much came in, and the rest is owed. A visit whose amounts are not all
known (unknown currency, a payment to review) is not called a debt: the projection says "unknown", not "owed".
This is the one count behind the "debtors" segment, the visits filter and the assistant's answer.
"""
from decimal import Decimal
from typing import Optional

from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import Session

from app.api.core.visit_settlement_projection import SettlementScope, read_settlement
from app.db.models.visit import Visit
from app.db.models.visit_settlement_entry import VisitSettlementEntry


def _candidates(db: Session, business_id: int, client_ids: Optional[set[int]]):
    query = db.query(Visit.id, Visit.client_id, Visit.specialist_id).filter(
        Visit.business_id == business_id, Visit.deleted_at.is_(None), Visit.status == "completed",
        or_(and_(Visit.payment_method.is_(None), Visit.manual_payment_recorded_at.is_(None)),
            exists().where(VisitSettlementEntry.visit_id == Visit.id, VisitSettlementEntry.kind == "manual_receipt")),
        Visit.currency_snapshot.is_not(None), Visit.price > 0)
    if client_ids is not None:
        if not client_ids:
            return []
        query = query.filter(Visit.client_id.in_(client_ids))
    return query.order_by(Visit.id).all()


def visit_debts(db: Session, business_id: Optional[int],
                client_ids: Optional[set[int]] = None) -> dict[int, tuple[int, str, Decimal]]:
    """{visit_id: (client_id, currency, owed)} for the salon's completed visits that are not fully paid."""
    if not business_id:
        return {}
    found = {}
    for visit_id, client_id, specialist_id in _candidates(db, business_id, client_ids):
        try:
            facts = read_settlement(db, SettlementScope(visit_id, business_id, client_id, specialist_id))
        except ValueError:
            continue
        if facts is None or facts.outstanding is None or facts.currency is None or facts.outstanding <= 0:
            continue
        found[visit_id] = (client_id, facts.currency, Decimal(facts.outstanding).quantize(Decimal("0.01")))
    return found


def client_debts(db: Session, business_id: Optional[int],
                 client_ids: Optional[set[int]] = None) -> dict[int, dict[str, Decimal]]:
    """{client_id: {currency: owed}} - never summed across currencies."""
    owed: dict[int, dict[str, Decimal]] = {}
    for client_id, currency, amount in visit_debts(db, business_id, client_ids).values():
        per = owed.setdefault(client_id, {})
        per[currency] = per.get(currency, Decimal("0.00")) + amount
    return owed
