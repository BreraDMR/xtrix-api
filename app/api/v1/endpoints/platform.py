"""Platform statistics for platform admins: every salon and its load (N4), growth (XT-1154);
manual connection of a salon to an offer (XT-1232)."""
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import invoices
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.offer_catalog import OFFER_PLAN_CODES, get_offer_by_code
from app.api.crud import crud_subscription
from app.db.models.ai_usage import AIUsage
from app.db.models.business import Business
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.employee import Employee
from app.db.models.invoice import Invoice
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.questionnaire_attachment import QuestionnaireAttachment
from app.db.models.subscription import Subscription
from app.db.models.subscription_plan import SubscriptionPlan
from app.db.models.transaction import Transaction
from app.db.models.user import User
from app.db.models.visit import Visit
from app.schemas.invoice import InvoiceOut, UnpaidInvoiceOut
from app.schemas.platform import (
    ManualSubscriptionIn,
    ManualSubscriptionOut,
    PlatformGrowthOut,
    PlatformRevenue,
    PlatformSalonStats,
    PlatformSignupDay,
    PlatformStatsOut,
    PlatformTotals,
)

router = APIRouter()

SORTS = ("visits_period", "messages_sent", "messages_failed", "ai_requests", "errors", "file_bytes",
         "clients", "staff", "created_at", "name")
COUNTS = ("staff", "clients", "visits_period", "visits_total", "messages_sent", "messages_failed",
          "ai_requests", "ai_failed", "files", "file_bytes")


@router.get("/stats", response_model=PlatformStatsOut)
def platform_stats(
    days: int = Query(30, ge=1, le=366, description="Period: visits booked, messages and AI requests made in the last N days"),
    sort: Literal[SORTS] = Query("visits_period"),
    page: int = Query(1, ge=1, le=10_000),
    per_page: int = Query(50, ge=1, le=200),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    since = utcnow() - timedelta(days=days)

    # one grouped query per source, joined to the salons: the cost doesn't grow with the number of salons
    owners = (select(User.business_id.label("bid"), func.min(User.email).label("owner_email"))
                           .where(User.role == "business_owner", User.deleted_at.is_(None), User.business_id.isnot(None))
                           .group_by(User.business_id)).subquery("owners")
    staff = (select(User.business_id.label("bid"), func.count(func.distinct(Employee.employee_user_id)).label("n"))
                          .select_from(Employee).join(User, User.id == Employee.business_owner_id)
                          .where(Employee.is_active.is_(True), User.role == "business_owner", User.business_id.isnot(None))
                          .group_by(User.business_id)).subquery("staff")
    clients = (select(ClientBusinessRelation.business_id.label("bid"), func.count().label("n"))
                            .group_by(ClientBusinessRelation.business_id)).subquery("clients")
    visits = (select(Visit.business_id.label("bid"),
                                  func.count().label("total"),
                                  func.count().filter(Visit.created_at >= since).label("period"))
                           .where(Visit.deleted_at.is_(None), Visit.business_id.isnot(None))
                           .group_by(Visit.business_id)).subquery("visits")
    messages = (select(NotificationOutbox.business_id.label("bid"),
                                    func.count().filter(NotificationOutbox.status == "sent").label("sent"),
                                    func.count().filter(NotificationOutbox.status == "failed").label("failed"))
                             .where(NotificationOutbox.created_at >= since, NotificationOutbox.business_id.isnot(None))
                             .group_by(NotificationOutbox.business_id)).subquery("messages")
    ai = (select(AIUsage.business_id.label("bid"), func.count().label("total"),
                              func.count().filter(AIUsage.succeeded.is_(False)).label("failed"))
                       .where(AIUsage.created_at >= since, AIUsage.business_id.isnot(None))
                       .group_by(AIUsage.business_id)).subquery("ai")
    files = (select(QuestionnaireAttachment.business_id.label("bid"), func.count().label("n"),
                                 func.coalesce(func.sum(QuestionnaireAttachment.size_bytes), 0).label("bytes"))
                          .where(QuestionnaireAttachment.uploaded_at.isnot(None))
                          .group_by(QuestionnaireAttachment.business_id)).subquery("files")

    z = lambda col: func.coalesce(col, 0)  # noqa: E731
    columns = {
        "staff": z(staff.c.n), "clients": z(clients.c.n),
        "visits_period": z(visits.c.period), "visits_total": z(visits.c.total),
        "messages_sent": z(messages.c.sent), "messages_failed": z(messages.c.failed),
        "ai_requests": z(ai.c.total), "ai_failed": z(ai.c.failed),
        "files": z(files.c.n), "file_bytes": z(files.c.bytes),
    }
    errors = columns["messages_failed"] + columns["ai_failed"]
    base = (select(Business.id, Business.name, Business.is_demo, Business.created_at, owners.c.owner_email,
                   *[col.label(key) for key, col in columns.items()], errors.label("errors"))
            .select_from(Business)
            .outerjoin(owners, owners.c.bid == Business.id).outerjoin(staff, staff.c.bid == Business.id)
            .outerjoin(clients, clients.c.bid == Business.id).outerjoin(visits, visits.c.bid == Business.id)
            .outerjoin(messages, messages.c.bid == Business.id).outerjoin(ai, ai.c.bid == Business.id)
            .outerjoin(files, files.c.bid == Business.id)
            .where(Business.deleted_at.is_(None)))
    rows_sq = base.subquery("rows")

    totals_row = db.execute(select(func.count().label("businesses"),
                                   *[func.coalesce(func.sum(rows_sq.c[k]), 0).label(k) for k in
                                     ("visits_period", "messages_sent", "messages_failed", "ai_requests",
                                      "ai_failed", "files", "file_bytes", "errors")])).mappings().one()
    total = int(totals_row["businesses"])

    order = rows_sq.c[sort]
    ordering = [order.asc() if sort == "name" else order.desc(), rows_sq.c.id.asc()]
    items = db.execute(select(rows_sq).order_by(*ordering).offset((page - 1) * per_page).limit(per_page)).mappings().all()

    return PlatformStatsOut(
        days=days,
        totals=PlatformTotals(**{k: int(v) for k, v in totals_row.items()}),
        items=[PlatformSalonStats(business_id=row["id"], name=row["name"], is_demo=bool(row["is_demo"]),
                                  created_at=row["created_at"], owner_email=row["owner_email"], errors=int(row["errors"]),
                                  **{k: int(row[k]) for k in COUNTS}) for row in items],
        total=total, page=page, per_page=per_page, pages=-(-total // per_page),
    )


# --- bank transfer invoices (I3): a platform admin confirms the money came --------------------------

def _admin(current_user: User, locale: str) -> None:
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))


@router.get("/invoices/unpaid", response_model=list[UnpaidInvoiceOut])
def unpaid_invoices(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    _admin(current_user, locale)
    rows = (db.query(Invoice, User.email).join(User, User.id == Invoice.user_id)
            .filter(Invoice.method == "bank_transfer", Invoice.paid_at.is_(None))
            .order_by(Invoice.due_on, Invoice.id).all())
    return [UnpaidInvoiceOut(id=invoice.id, number=invoice.number, issued_on=invoice.issued_on, due_on=invoice.due_on,
                             currency=invoice.currency, total=invoice.total, buyer=invoice.buyer, payer_email=email)
            for invoice, email in rows]


@router.post("/invoices/{invoice_id}/paid", response_model=InvoiceOut)
def mark_invoice_paid(
    invoice_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """The transfer arrived: the invoice is paid and the plan runs its full period from the issue date."""
    _admin(current_user, locale)
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).with_for_update().first()
    if invoice is None or invoice.method != "bank_transfer":
        raise HTTPException(status_code=404, detail=_("invoice_not_found", locale))
    if invoice.paid_at is not None:
        raise HTTPException(status_code=409, detail={"code": "invoice_already_paid"})
    invoices.mark_paid(db, invoice)
    db.commit()
    return invoice


# --- growth (XT-1154): sign-ups, trials turning paid, subscription revenue, churn ----------------------

ACTIVE = ("active", "pending_cancellation")


@router.get("/growth", response_model=PlatformGrowthOut)
def platform_growth(
    days: int = Query(30, ge=1, le=366, description="Period: the last N days"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    _admin(current_user, locale)
    now = utcnow()
    since = now - timedelta(days=days)

    day = func.date(Business.created_at)
    signups = [PlatformSignupDay(day=d, salons=n) for d, n in db.execute(
        select(day, func.count()).where(Business.created_at >= since, Business.is_demo.is_(False))
        .group_by(day).order_by(day)).all()]

    trial, paid = Subscription.is_trial.is_(True), Subscription.is_trial.is_(False)
    trials_started = db.scalar(select(func.count()).where(trial, Subscription.created_at >= since)) or 0
    ended = select(Subscription.user_id).where(trial, Subscription.trial_end >= since, Subscription.trial_end <= now)
    trials_ended = db.scalar(select(func.count(func.distinct(Subscription.user_id))).where(
        trial, Subscription.trial_end >= since, Subscription.trial_end <= now)) or 0
    trials_converted = db.scalar(select(func.count(func.distinct(Subscription.user_id))).where(
        paid, Subscription.user_id.in_(ended))) or 0

    first_paid = (select(Subscription.user_id, func.min(Subscription.created_at).label("first"))
                  .where(paid).group_by(Subscription.user_id)).subquery()
    new_paying = db.scalar(select(func.count()).select_from(first_paid).where(first_paid.c.first >= since)) or 0
    paying_now = select(Subscription.user_id).where(paid, Subscription.status.in_(ACTIVE))
    active_paying = db.scalar(select(func.count(func.distinct(Subscription.user_id))).where(
        paid, Subscription.status.in_(ACTIVE))) or 0
    churned = db.scalar(select(func.count(func.distinct(Subscription.user_id))).where(
        paid, Subscription.status.in_(("cancelled", "expired")), Subscription.cancelled_at >= since,
        Subscription.user_id.not_in(paying_now))) or 0

    revenue = [PlatformRevenue(currency=currency.upper(), amount=Decimal(total).quantize(Decimal("0.01")))
               for currency, total in db.execute(
                   select(func.upper(Transaction.currency), func.sum(Transaction.amount))
                   .where(Transaction.status == "succeeded", Transaction.transaction_date >= since)
                   .group_by(func.upper(Transaction.currency)).order_by(func.upper(Transaction.currency))).all()]

    rate = lambda part, whole: round(part / whole, 4) if whole else None  # noqa: E731
    return PlatformGrowthOut(
        days=days, signups=signups, signups_total=sum(s.salons for s in signups),
        trials_started=trials_started, trials_ended=trials_ended, trials_converted=trials_converted,
        conversion_rate=rate(trials_converted, trials_ended), new_paying=new_paying, active_paying=active_paying,
        churned=churned, churn_rate=rate(churned, active_paying + churned), revenue=revenue,
    )


# --- manual connection (XT-1232): while online payment is off, an admin connects a salon to an offer ----

def _offer_plan(db: Session, offer) -> SubscriptionPlan:
    """The plan row a catalogue offer's subscription points to. Without a mapped plan, one inactive row per
    offer carries the catalogue's name, price and currency: it is never listed or sold."""
    code = OFFER_PLAN_CODES.get(offer.code) or f"offer_{offer.code}"
    plan = crud_subscription.get_plan_by_code(db, code)
    if plan is None:
        plan = SubscriptionPlan(code=code, name=offer.name, period_days=30, price=offer.price,
                                currency=offer.currency.lower(), is_active=False, is_trial=False)
        db.add(plan)
        db.flush()
    return plan


def _manual_out(sub: Subscription, owner: User, business_name: str | None) -> ManualSubscriptionOut:
    offer = get_offer_by_code(sub.offer_code, include_draft=True)
    return ManualSubscriptionOut(id=sub.id, user_id=owner.id, owner_email=owner.email, business_name=business_name,
                                 offer_code=sub.offer_code, product=offer.product if offer else "crm",
                                 period_end=sub.current_period_end, created_at=sub.created_at)


def _business_name(db: Session, owner: User) -> str | None:
    if not owner.business_id:
        return None
    return db.scalar(select(Business.name).where(Business.id == owner.business_id))


@router.post("/manual-subscriptions", response_model=ManualSubscriptionOut, status_code=201)
def connect_manually(
    body: ManualSubscriptionIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Connect the salon of this owner to an approved offer until period_end: its limits and price, provider
    manual. The product's trial ends; an earlier manual plan of the product is replaced; a live card plan wins."""
    _admin(current_user, locale)
    owner = db.query(User).filter(func.lower(User.email) == body.owner_email.strip().lower(),
                                  User.deleted_at.is_(None)).first()
    if owner is None:
        raise HTTPException(status_code=404, detail={"code": "owner_not_found"})
    if owner.role not in ("business_owner", "specialist") or \
            crud_subscription.subscription_payer_id(db, owner) != owner.id:
        # staff ride on their owner's plan, a co-owner on the super owner's
        raise HTTPException(status_code=400, detail={"code": "not_a_payer"})
    offer = get_offer_by_code(body.offer_code, include_draft=False)
    if offer is None:
        raise HTTPException(status_code=400, detail={"code": "offer_not_available"})

    from app.api.core.subscription_access import product_subscriptions
    live = product_subscriptions(db, owner.id, offer.product)
    if any(not sub.is_trial and sub.provider != "manual" for sub in live):
        raise HTTPException(status_code=409, detail={"code": "paid_subscription_exists"})
    now = utcnow()
    for sub in live:
        sub.status, sub.current_period_end = "expired", now
        if not sub.is_trial:
            sub.cancelled_at = now

    ends = datetime.combine(body.period_end + timedelta(days=1), time.min)
    sub = Subscription(user_id=owner.id, plan_id=_offer_plan(db, offer).id, offer_code=offer.code, status="active",
                       provider="manual", current_period_end=ends, is_trial=False)
    db.add(sub)
    db.commit()
    db.refresh(sub)
    return _manual_out(sub, owner, _business_name(db, owner))


@router.get("/manual-subscriptions", response_model=list[ManualSubscriptionOut])
def manual_subscriptions(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Salons connected by hand that still have access, the soonest end first."""
    _admin(current_user, locale)
    rows = (db.query(Subscription, User).join(User, User.id == Subscription.user_id)
            .filter(Subscription.provider == "manual", Subscription.status.in_(ACTIVE),
                    Subscription.current_period_end > utcnow())
            .order_by(Subscription.current_period_end, Subscription.id).all())
    return [_manual_out(sub, owner, _business_name(db, owner)) for sub, owner in rows]
