"""A salon owner connects the salon's Stripe account for client deposits (G3)."""
import logging

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import stripe_connect
from app.api.core.i18n import _
from app.api.core.permissions import require_business_id
from app.api.middleware.rate_limit import SENSITIVE_LIMIT, limiter
from app.db.models.business import Business
from app.db.models.user import User
from app.schemas.payment_connect import PaymentConnectLinkOut, PaymentConnectStatusOut

router = APIRouter()
logger = logging.getLogger(__name__)


def _owned_business(db: Session, user: User, locale: str) -> Business:
    # money goes to the salon's account: only its owner sets it up, not staff and not platform admins
    if user.role != "business_owner":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    business = db.get(Business, require_business_id(user, db, locale))
    if business is None or business.deleted_at is not None:
        raise HTTPException(status_code=403, detail=_("business_required", locale))
    return business


@router.get("", response_model=PaymentConnectStatusOut)
def connect_status(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business = _owned_business(db, current_user, locale)
    # no row lock: a network call runs here, and two refreshes write the same values
    row = stripe_connect.account_of(db, business.id)
    available = stripe_connect.available()
    if row is not None and available:
        try:
            stripe_connect.refresh(row)
            db.commit()
        except stripe.StripeError as exc:
            db.rollback()
            logger.warning("Stripe account refresh failed for business %s: %s", business.id, type(exc).__name__)
    return PaymentConnectStatusOut(
        available=available, connected=bool(row and row.charges_enabled),
        charges_enabled=bool(row and row.charges_enabled), payouts_enabled=bool(row and row.payouts_enabled),
        details_submitted=bool(row and row.details_submitted),
    )


@router.post("/onboarding", response_model=PaymentConnectLinkOut)
@limiter.limit(SENSITIVE_LIMIT)
def connect_onboarding(
    request: Request,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """A one-time Stripe-hosted onboarding link for the salon's Express account."""
    business = _owned_business(db, current_user, locale)
    if not stripe_connect.available():
        raise HTTPException(status_code=503, detail=_("payments_connect_unavailable", locale))
    try:
        row = stripe_connect.ensure_account(db, business)
        db.commit()
        url = stripe_connect.onboarding_url(row)
    except stripe.StripeError as exc:
        db.rollback()
        logger.error("Stripe onboarding failed for business %s: %s", business.id, type(exc).__name__)
        raise HTTPException(status_code=502, detail=_("payments_connect_failed", locale))
    return PaymentConnectLinkOut(url=url)
