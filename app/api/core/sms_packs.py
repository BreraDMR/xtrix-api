"""SMS packs a salon buys once (XT-1230): the catalogue, the Stripe Checkout and what a payment brings.

Prices are final (the seller doesn't charge VAT) and live here only. Parts never expire and packs add up. A pack is
credited by the signed webhook alone, once per Checkout session; coming back from the payment page proves nothing.
"""
from dataclasses import dataclass
from decimal import Decimal

import stripe
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.api.core import sms_balance, stripe_billing
from app.api.core.config import settings
from app.api.core.i18n import _, normalize_locale
from app.api.core.logger import logger
from app.db.models.business import Business
from app.db.models.stripe_checkout import StripeCheckoutState
from app.db.models.subscription import Subscription
from app.db.models.transaction import Transaction
from app.db.models.user import User

GIFT_PARTS = 50


@dataclass(frozen=True)
class SmsPack:
    code: str
    parts: int
    price: Decimal
    currency: str = "CZK"

    @property
    def cents(self) -> int:
        return int(self.price * 100)


PACKS = (SmsPack("sms_300", 300, Decimal("490.00")), SmsPack("sms_1000", 1000, Decimal("1490.00")),
         SmsPack("sms_3000", 3000, Decimal("4190.00")), SmsPack("sms_5000", 5000, Decimal("6490.00")))
BY_CODE = {pack.code: pack for pack in PACKS}


def checkout_available() -> bool:
    # without our own SMS account the parts could not be spent, so they are not sold
    return bool(settings.stripe_api_key and not settings.pilot_mode_enabled and sms_balance.platform_ready())


def create_checkout(db: Session, user: User, business: Business, pack: SmsPack, request_id: str,
                    locale: str | None) -> dict:
    """A one-time Checkout session; the same request id gives the same session (Stripe's idempotency key)."""
    if settings.pilot_mode_enabled:
        raise HTTPException(503, detail={"code": "pilot_checkout_unavailable"})
    stripe_billing.configured()
    if not sms_balance.platform_ready():
        raise HTTPException(503, detail={"code": "sms_unavailable"})
    tag = stripe_billing.env_tag()
    metadata = {"env": tag, "user_id": str(user.id), "business_id": str(business.id), "sms_pack": pack.code}
    # the payer's Stripe customer when a plan checkout made one; this one never creates or lists customers
    state = db.get(StripeCheckoutState, user.id)
    payer = ({"customer": state.customer_id} if state and state.customer_id
             else {"customer_email": user.email} if user.email else {})
    back = f"{settings.frontend_url.rstrip('/')}/app/subscription"
    try:
        session = stripe_billing.as_dict(stripe.checkout.Session.create(
            mode="payment", locale=normalize_locale(locale),
            line_items=[{"quantity": 1, "price_data": {
                "currency": pack.currency.lower(), "unit_amount": pack.cents,
                "product_data": {"name": f"Xtrix: {pack.parts} SMS"}}}],
            success_url=f"{back}?sms=success", cancel_url=f"{back}?sms=canceled",
            metadata=metadata, payment_intent_data={"metadata": metadata}, **payer,
            idempotency_key=f"xtrix-sms-{tag}-{business.id}-{request_id}"))
    except stripe.IdempotencyError as exc:
        raise HTTPException(409, detail={"code": "sms_checkout_request_conflict",
                                         "message": _("request_conflict", locale)}) from exc
    return {"session_id": session["id"], "url": session["url"]}


def credit_purchase(db: Session, session: dict) -> None:
    """Add the parts of one paid Checkout session. The caller (the webhook) commits."""
    metadata = stripe_billing.as_dict(session.get("metadata")) or {}
    code = metadata.get("sms_pack")
    if not code or not stripe_billing.is_ours(metadata) or session.get("payment_status") != "paid":
        return
    pack = BY_CODE.get(code)
    business_id = str(metadata.get("business_id") or "")
    problem = None
    if pack is None:
        problem = "unknown pack"
    elif session.get("amount_total") != pack.cents or str(session.get("currency") or "").upper() != pack.currency:
        problem = "the amount or currency is not the pack's"
    elif not business_id.isdigit() or db.get(Business, int(business_id)) is None:
        problem = "unknown salon"
    if problem:
        # someone paid and got nothing: this needs a person. Only Stripe's id, never the payer's details
        logger.error("SMS pack payment %s was not credited: %s", session.get("id"), problem)
        return
    sms_balance.top_up(db, int(business_id), "purchase", pack.parts, stripe_session_id=session["id"],
                       amount=pack.price, currency=pack.currency)


def gift_for_first_payment(db: Session, sub: Subscription, transaction: Transaction) -> None:
    """50 parts for the salon whose owner has just paid for the CRM for the first time. The caller commits."""
    from app.api.core.subscription_access import product_subscriptions
    if (transaction.amount or 0) <= 0:
        return
    crm = [row.id for row in product_subscriptions(db, sub.user_id, "crm", live_only=False)]
    if sub.id not in crm:
        return
    paid_before = db.query(Transaction.id).filter(
        Transaction.subscription_id.in_(crm), Transaction.status == "succeeded", Transaction.amount > 0,
        Transaction.id != transaction.id).first()
    payer = db.get(User, sub.user_id)
    if paid_before is None and payer is not None and payer.business_id:
        sms_balance.top_up(db, payer.business_id, "gift", GIFT_PARTS)
