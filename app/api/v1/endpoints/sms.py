"""The salon's prepaid SMS: what is left, the journal and buying a pack (XT-1230)."""
from datetime import timedelta

import stripe
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import message_routes, sms_alerts, sms_balance, sms_packs
from app.api.core.clock import utcnow
from app.api.core.logger import logger
from app.api.core.pagination import MAX_PAGE, PaginatedResponse
from app.api.middleware.rate_limit import SENSITIVE_LIMIT, limiter
from app.api.v1.endpoints.salon_exit import _salon
from app.db.models.sms_balance import SmsBalance, SmsLedger
from app.db.models.user import User
from app.schemas.sms import SmsCheckoutIn, SmsCheckoutOut, SmsLedgerOut, SmsPackOut, SmsStateOut

router = APIRouter()


@router.get("", response_model=SmsStateOut, summary="Prepaid SMS of the salon (XT-1230)")
def get_sms(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business = _salon(db, current_user, locale)
    balance = db.get(SmsBalance, business.id)
    left, level = (balance.parts_left, balance.full_level) if balance else (0, 0)
    return SmsStateOut(
        parts_left=left, full_level=level, low=sms_alerts.is_low(left, level),
        own_account=sms_balance.own_account(db, business.id), delivery_enabled=message_routes.delivery_open("sms"),
        checkout_available=sms_packs.checkout_available(),
        spent_30d=sms_balance.spent(db, business.id, utcnow() - timedelta(days=30)),
        packs=[SmsPackOut(code=p.code, parts=p.parts, price=p.price, currency=p.currency) for p in sms_packs.PACKS])


@router.get("/ledger", response_model=PaginatedResponse[SmsLedgerOut], summary="How the SMS came and went (XT-1230)")
def get_sms_ledger(
    page: int = Query(1, ge=1, le=MAX_PAGE),
    per_page: int = Query(20, ge=1, le=100),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    query = db.query(SmsLedger).filter(SmsLedger.business_id == _salon(db, current_user, locale).id)
    rows = query.order_by(SmsLedger.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    return PaginatedResponse[SmsLedgerOut].create([SmsLedgerOut.model_validate(row) for row in rows], query.count(),
                                                  page, per_page)


@router.post("/checkout", response_model=SmsCheckoutOut, summary="Pay for an SMS pack by card (XT-1230)",
             responses={409: {"description": "The key was used for another pack (`sms_checkout_request_conflict`)."},
                        503: {"description": "Pilot (`pilot_checkout_unavailable`), SMS not set up "
                                             "(`sms_unavailable`) or Stripe is not reachable."}})
@limiter.limit(SENSITIVE_LIMIT)
def create_sms_checkout(
    request: Request,
    payload: SmsCheckoutIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """The parts are added when Stripe confirms the payment, not when the browser comes back."""
    business = _salon(db, current_user, locale)
    try:
        return sms_packs.create_checkout(db, current_user, business, sms_packs.BY_CODE[payload.pack],
                                         payload.client_request_id, locale)
    except stripe.StripeError as exc:
        logger.warning("SMS checkout failed for business %s: %s", business.id, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Stripe is temporarily unavailable") from exc
