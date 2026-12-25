"""Visitor wallet: what the account holds in each salon where it was given the client card.

Like the history, access comes only from an active client-scope grant: a one-visit grant
or a matching e-mail on some other card opens nothing. Certificates are those of the same
salons sent to or bought with the account's verified e-mail; the full code is never shown.
"""
from sqlalchemy.orm import Session

from app.api.core import gift_service
from app.api.core.loyalty_balance_view import balance_payload
from app.db.models.business import Business
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.loyalty_program import LoyaltyLevel
from app.db.models.visitor_access import VisitorGrant
from app.db.models.visitor_account import VisitorAccount

MAX_SALONS = 50


def _has_anything(salon: dict) -> bool:
    return bool(salon["points"] or salon["level_name"] or salon["certificates"]
                or any(balance["amount"] for balance in salon["cashback_balances"]))


def wallet(db: Session, account_id: int) -> list[dict]:
    account = db.get(VisitorAccount, account_id)
    if account is None:
        return []
    rows = (
        db.query(VisitorGrant.business_id, VisitorGrant.client_id, Business.name)
        .join(Business, Business.id == VisitorGrant.business_id)
        .join(Client, Client.id == VisitorGrant.client_id)
        .filter(
            VisitorGrant.account_id == account_id,
            VisitorGrant.scope == "client",
            VisitorGrant.revoked_at.is_(None),
            Business.deleted_at.is_(None),
            Client.deleted_at.is_(None),
        )
        .order_by(Business.name, Business.id)
        .limit(MAX_SALONS)
        .all()
    )
    salons = []
    for business_id, client_id, business_name in rows:
        relation = (
            db.query(ClientBusinessRelation)
            .filter(ClientBusinessRelation.client_id == client_id,
                    ClientBusinessRelation.business_id == business_id)
            .first()
        )
        level = db.get(LoyaltyLevel, relation.loyalty_level_id) if relation and relation.loyalty_level_id else None
        salon = {
            "business_id": business_id,
            "business_name": business_name,
            "points": float(relation.loyalty_points or 0) if relation else 0.0,
            **balance_payload(db, client_id, business_id),
            "level_name": level.name if level else None,
            "level_benefits": level.benefits if level else None,
            "certificates": gift_service.client_certificates(db, business_id, account.email_canonical),
        }
        if _has_anything(salon):
            salons.append(salon)
    return salons
