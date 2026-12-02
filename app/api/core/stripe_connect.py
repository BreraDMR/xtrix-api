"""Salon payment accounts on Stripe Connect (Express) for client deposits (G3).

Only test keys: a live key, the pilot mode or production turn Connect off, whatever else is set.
"""
from typing import Any, Optional

import stripe
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.business import Business
from app.db.models.business_payment_account import BusinessPaymentAccount

PROVIDER = "stripe_connect"


def available() -> bool:
    return (settings.service_payment_provider.strip().lower() == PROVIDER
            and settings.stripe_api_key.startswith("sk_test_")
            and not settings.pilot_mode_enabled
            and settings.environment != "production")


def _client() -> None:
    stripe.api_key = settings.stripe_api_key


def _get(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def account_of(db: Session, business_id: int, *, for_update: bool = False) -> Optional[BusinessPaymentAccount]:
    query = db.query(BusinessPaymentAccount).filter(BusinessPaymentAccount.business_id == business_id)
    if for_update:
        query = query.with_for_update()
    return query.first()


def ensure_account(db: Session, business: Business) -> BusinessPaymentAccount:
    """The salon's Express account, made on first use. The caller commits."""
    row = account_of(db, business.id, for_update=True)
    if row is not None:
        return row
    _client()
    remote = stripe.Account.create(
        type="express",
        country="CZ",
        email=business.email or None,
        business_profile={"name": business.name[:100]},
        capabilities={"card_payments": {"requested": True}, "transfers": {"requested": True}},
        metadata={"business_id": str(business.id)},
        # a retry after a lost response must not open a second account for the salon
        idempotency_key=f"xtrix-connect-business-{business.id}",
    )
    row = BusinessPaymentAccount(business_id=business.id, provider="stripe", account_id=_get(remote, "id"))
    db.add(row)
    db.flush()
    return row


def onboarding_url(row: BusinessPaymentAccount) -> str:
    _client()
    base = settings.frontend_url.rstrip("/")
    link = stripe.AccountLink.create(
        account=row.account_id,
        type="account_onboarding",
        refresh_url=f"{base}/app/business?payments=refresh",
        return_url=f"{base}/app/business?payments=return",
    )
    return _get(link, "url")


def refresh(row: BusinessPaymentAccount) -> BusinessPaymentAccount:
    """Copy the account state from Stripe. The caller commits."""
    _client()
    remote = stripe.Account.retrieve(row.account_id)
    row.charges_enabled = bool(_get(remote, "charges_enabled"))
    row.payouts_enabled = bool(_get(remote, "payouts_enabled"))
    row.details_submitted = bool(_get(remote, "details_submitted"))
    row.updated_at = utcnow()
    return row
