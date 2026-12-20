"""Salon promo codes (I6a, decided 08.12 by the default answer).

A code is a discount at payment. Applying it books a loyalty `spent` row that carries only the discount
(no points, no cashback) and the code's id, so the settlement, the price after loyalty and the salary
base read it like a bonus payment. The code and the bonuses share the program's cap ("pay with bonuses
up to N %"); one code per visit; without an active loyalty program there are no codes.
"""
from datetime import date
from decimal import ROUND_DOWN, Decimal

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.core import cashback_wallets
from app.api.core.i18n import _
from app.api.crud import crud_loyalty
from app.db.models.business import Business
from app.db.models.loyalty_program import LoyaltyTransaction
from app.db.models.promo_code import PromoCode
from app.schemas.limits import ISO_4217
from app.schemas.promo_code import PromoCodeCreate, PromoCodeUpdate

CENT = Decimal("0.01")


def _uses(db: Session, code_ids: list[int]) -> dict[int, int]:
    if not code_ids:
        return {}
    rows = (db.query(LoyaltyTransaction.promo_code_id, func.count(LoyaltyTransaction.id))
            .filter(LoyaltyTransaction.promo_code_id.in_(code_ids)).group_by(LoyaltyTransaction.promo_code_id))
    return dict(rows.all())


def out(code: PromoCode, uses: int) -> dict:
    return {"id": code.id, "code": code.code, "percent": code.percent, "amount": code.amount,
            "currency": code.currency, "starts_on": code.starts_on, "ends_on": code.ends_on,
            "max_uses": code.max_uses, "once_per_client": code.once_per_client, "is_active": code.is_active,
            "uses": uses}


def list_codes(db: Session, business_id: int) -> list[dict]:
    codes = db.query(PromoCode).filter(PromoCode.business_id == business_id).order_by(PromoCode.id).all()
    uses = _uses(db, [c.id for c in codes])
    return [out(c, uses.get(c.id, 0)) for c in codes]


def create(db: Session, business_id: int, user_id: int, data: PromoCodeCreate, locale: str) -> dict:
    word = data.code.upper()
    if db.query(PromoCode.id).filter(PromoCode.business_id == business_id, PromoCode.code == word).first():
        raise HTTPException(status_code=409, detail=_("promo_code_exists", locale))
    currency = None
    if data.amount is not None:
        currency = db.query(Business.currency).filter(Business.id == business_id).scalar()
    code = PromoCode(business_id=business_id, code=word, percent=data.percent, amount=data.amount, currency=currency,
                     starts_on=data.starts_on, ends_on=data.ends_on, max_uses=data.max_uses,
                     once_per_client=data.once_per_client, is_active=True, created_by_id=user_id)
    db.add(code)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=_("promo_code_exists", locale)) from None
    return out(code, 0)


def update(db: Session, business_id: int, code_id: int, data: PromoCodeUpdate, locale: str) -> dict:
    code = db.query(PromoCode).filter(PromoCode.id == code_id, PromoCode.business_id == business_id).one_or_none()
    if code is None:
        raise HTTPException(status_code=404, detail=_("promo_code_not_found", locale))
    changes = data.model_dump(exclude_unset=True)
    if changes.get("ends_on") and code.starts_on and changes["ends_on"] < code.starts_on:
        raise HTTPException(status_code=422, detail=_("date_range_invalid", locale))
    for field, value in changes.items():
        if field == "is_active" and value is None:
            continue
        setattr(code, field, value)
    db.commit()
    return out(code, _uses(db, [code.id]).get(code.id, 0))


def _refuse(status: int, key: str, locale: str):
    raise HTTPException(status_code=status, detail=_(key, locale))


def apply(db: Session, business_id: int, client_id: int, visit_id: int, word: str, locale: str,
          today: date | None = None) -> dict:
    """Book the code's discount on the visit. The caller checked the visit is the user's to touch."""
    today = today or date.today()
    try:
        visit = crud_loyalty.lock_loyalty_visit(db, visit_id, client_id, business_id)
        from app.api.core.loyalty_settlement_guard import ensure_spend_allowed
        ensure_spend_allowed(db, visit.id, business_id)
        program = crud_loyalty.lock_loyalty_program(db, business_id)
    except ValueError as error:
        db.rollback()
        status = 404 if str(error) == "visit_not_found" else 409
        _refuse(status, str(error), locale)
    except cashback_wallets.CashbackError as error:
        db.rollback()
        _refuse(409, str(error), locale)
    if program is None or not program.is_active:
        db.rollback()
        _refuse(400, "promo_code_needs_loyalty", locale)
    code = (db.query(PromoCode).filter(PromoCode.business_id == business_id, PromoCode.code == word.strip().upper())
            .with_for_update().one_or_none())
    if (code is None or not code.is_active or (code.starts_on and today < code.starts_on)
            or (code.ends_on and today > code.ends_on)):
        db.rollback()
        _refuse(400, "promo_code_invalid", locale)
    ledger = LoyaltyTransaction
    if db.query(ledger.id).filter(ledger.visit_id == visit.id, ledger.promo_code_id.is_not(None)).first():
        db.rollback()
        _refuse(409, "promo_code_visit_has_one", locale)
    if code.max_uses is not None and _uses(db, [code.id]).get(code.id, 0) >= code.max_uses:
        db.rollback()
        _refuse(409, "promo_code_used_up", locale)
    if code.once_per_client and db.query(ledger.id).filter(ledger.promo_code_id == code.id,
                                                           ledger.client_id == client_id).first():
        db.rollback()
        _refuse(409, "promo_code_client_used", locale)
    unit = visit.currency_snapshot
    price = Decimal(str(visit.price or 0))
    if unit not in ISO_4217 or not price.is_finite() or price <= 0 or (code.amount is not None and code.currency != unit):
        db.rollback()
        _refuse(400, "promo_code_currency", locale)
    percent = Decimal(str(program.max_bonus_payment_percent if program.max_bonus_payment_percent is not None else 100))
    cap = (price * percent / 100).quantize(CENT, rounding=ROUND_DOWN)
    left = cap - discounted(db, visit.id, unit)
    wanted = (price * code.percent / 100) if code.percent is not None else code.amount
    discount = min(wanted, left).quantize(CENT, rounding=ROUND_DOWN)
    if discount <= 0:
        db.rollback()
        _refuse(409, "promo_code_cap_reached", locale)
    relation = crud_loyalty.get_client_loyalty_balance(db, client_id, business_id)
    db.add(LoyaltyTransaction(
        client_id=client_id, business_id=business_id, program_id=program.id, transaction_type="spent",
        points_amount=0.0, cashback_amount=0.0,
        points_balance_after=relation.loyalty_points if relation is not None else 0.0,
        cashback_balance_after=relation.loyalty_cashback if relation is not None else 0.0,
        discount_currency=unit, discount_amount_exact=discount, visit_id=visit.id, promo_code_id=code.id,
        description=f"Promo code {code.code}"))
    db.commit()
    return {"promo_code_id": code.id, "discount_amount": discount, "currency": unit}


def discounted(db: Session, visit_id: int, unit: str) -> Decimal:
    """Loyalty discounts already on the visit (bonuses and codes), in its currency - one cap for all of them."""
    total = db.query(func.coalesce(func.sum(LoyaltyTransaction.discount_amount_exact), 0)).filter(
        LoyaltyTransaction.visit_id == visit_id, LoyaltyTransaction.transaction_type == "spent",
        LoyaltyTransaction.discount_currency == unit).scalar()
    return Decimal(str(total))
