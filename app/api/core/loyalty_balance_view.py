"""Expose exact unit wallets and a labelled compatibility scalar, without FX."""
from dataclasses import asdict

from sqlalchemy import select

from app.api.core import cashback_wallets
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.loyalty_program import LoyaltyLevel


def balance_payload(db, client_id, business_id):
    wallets = cashback_wallets.balances(db, client_id, business_id)
    if not wallets:
        amount, currency = 0.0, None
    elif len(wallets) == 1 and wallets[0].currency is not None:
        amount, currency = float(wallets[0].amount), wallets[0].currency
    else:
        amount, currency = None, None
    return {'cashback': amount, 'cashback_currency': currency,
            'cashback_balances': [asdict(wallet) for wallet in wallets]}


def list_summaries(db, client_ids, business_id):
    """Points, level and wallets for a page of the clients list: three queries, whatever the page size."""
    client_ids = list(client_ids)
    if not client_ids:
        return {}
    relations = {row.client_id: row for row in db.execute(select(
        ClientBusinessRelation.client_id, ClientBusinessRelation.loyalty_points, ClientBusinessRelation.loyalty_level_id,
    ).where(ClientBusinessRelation.client_id.in_(client_ids), ClientBusinessRelation.business_id == business_id)).all()}
    level_ids = {row.loyalty_level_id for row in relations.values() if row.loyalty_level_id}
    levels = dict(db.execute(select(LoyaltyLevel.id, LoyaltyLevel.name).where(LoyaltyLevel.id.in_(level_ids))).all()) if level_ids else {}
    wallets = cashback_wallets.balances_for_clients(db, client_ids, business_id)
    summaries = {}
    for client_id in client_ids:
        relation = relations.get(client_id)
        summaries[client_id] = {
            'points': float(relation.loyalty_points or 0) if relation else 0.0,
            'level_name': levels.get(relation.loyalty_level_id) if relation else None,
            'cashback_balances': [asdict(wallet) for wallet in wallets.get(client_id, ())],
        }
    return summaries
