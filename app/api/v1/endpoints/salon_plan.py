"""The salon's plan for a month against the fact (I5b).

Fact: completed visits of the month (month bounds in the salon's time zone) in the plan currency, by their
stored price, plus product sales in that currency that were not voided. Completed visits in other currencies
are never converted - only counted in `other_currency_visits`.
"""
from datetime import date, datetime, time
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.i18n import _
from app.api.core.money_slices import from_cents, quote_cents, quote_currency
from app.api.core.permissions import can_view_financials, get_user_business_id
from app.db.models.business import Business
from app.db.models.salon_plan import SalonPlan
from app.db.models.stock import ProductSale
from app.db.models.user import User
from app.db.models.visit import Visit

router = APIRouter()
MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"


class SalonPlanIn(BaseModel):
    revenue_target: Optional[Decimal] = Field(None, ge=0, max_digits=14, decimal_places=2,
                                              description="In the salon currency; null = no revenue plan")
    visits_target: Optional[int] = Field(None, ge=0, le=1_000_000)


class SalonPlanOut(BaseModel):
    month: str
    currency: str
    revenue_target: Optional[Decimal] = None
    visits_target: Optional[int] = None
    revenue_fact: Decimal
    visits_fact: int = Field(..., description="Completed visits of the month, any currency")
    other_currency_visits: int = Field(..., description="Completed visits not in the plan currency (not in revenue)")


def _salon(db: Session, current_user: User, locale: str) -> Business:
    if not can_view_financials(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    business_id = get_user_business_id(current_user, db)
    salon = db.query(Business).filter(Business.id == business_id).first() if business_id else None
    if salon is None:
        raise HTTPException(status_code=403, detail=_("business_required", locale))
    return salon


def _first_day(month: str) -> date:
    year, number = month.split("-")
    return date(int(year), int(number), 1)


def _bounds(salon: Business, first: date) -> tuple[datetime, datetime]:
    """The month in the salon's time zone, as naive UTC like the stored times."""
    try:
        zone = ZoneInfo(salon.timezone or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    following = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    utc = ZoneInfo("UTC")
    start = datetime.combine(first, time.min, tzinfo=zone).astimezone(utc).replace(tzinfo=None)
    end = datetime.combine(following, time.min, tzinfo=zone).astimezone(utc).replace(tzinfo=None)
    return start, end


def _out(db: Session, salon: Business, first: date) -> SalonPlanOut:
    plan = db.query(SalonPlan).filter(SalonPlan.business_id == salon.id, SalonPlan.month == first).first()
    currency = plan.currency if plan else (salon.currency or "EUR")
    start, end = _bounds(salon, first)
    came = (Visit.business_id == salon.id, Visit.deleted_at.is_(None), Visit.status == "completed",
            Visit.date_start >= start, Visit.date_start < end)
    in_currency = quote_currency() == currency
    cents, visits, other = db.query(
        func.coalesce(func.sum(quote_cents()).filter(in_currency), 0),
        func.count(),
        func.count().filter(~in_currency | quote_currency().is_(None)),
    ).filter(*came).one()
    sales = db.query(func.coalesce(func.sum(ProductSale.total), 0)).filter(
        ProductSale.business_id == salon.id, ProductSale.voided_at.is_(None), ProductSale.currency == currency,
        ProductSale.sold_at >= start, ProductSale.sold_at < end).scalar()
    return SalonPlanOut(month=first.strftime("%Y-%m"), currency=currency,
                        revenue_target=plan.revenue_target if plan else None,
                        visits_target=plan.visits_target if plan else None,
                        revenue_fact=from_cents(cents) + Decimal(sales), visits_fact=int(visits),
                        other_currency_visits=int(other))


@router.get("", response_model=SalonPlanOut, summary="The salon's plan for a month against the fact")
def get_plan(month: str = Query(..., pattern=MONTH, description="YYYY-MM"), db: Session = Depends(deps.get_db),
             current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    salon = _salon(db, current_user, locale)
    return _out(db, salon, _first_day(month))


@router.put("/{month}", response_model=SalonPlanOut, summary="Set the salon's plan for a month")
def set_plan(body: SalonPlanIn, month: str = Path(..., pattern=MONTH, description="YYYY-MM"),
             db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
             locale: str = Depends(deps.get_locale)):
    if current_user.role != "business_owner":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    salon = _salon(db, current_user, locale)
    first = _first_day(month)
    # one writer at a time per salon: the first plan of a month is an insert
    db.query(Business).filter(Business.id == salon.id).with_for_update().first()
    plan = (db.query(SalonPlan).filter(SalonPlan.business_id == salon.id, SalonPlan.month == first)
            .with_for_update().first())
    if plan is None:
        plan = SalonPlan(business_id=salon.id, month=first, currency=salon.currency or "EUR")
        db.add(plan)
    plan.revenue_target = body.revenue_target
    plan.visits_target = body.visits_target
    plan.updated_by_id = current_user.id
    db.commit()
    return _out(db, salon, first)
