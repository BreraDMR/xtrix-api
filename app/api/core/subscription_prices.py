"""R23: the subscription price does not change without warning (decision 23.12).

A payer's price is locked per plan (`subscription_price_locks`) when they first pay for it. A platform admin who
raises the plan price changes it for new salons at once; every payer with a locked price gets one letter and keeps
the old price until the first renewal on or after 60 days from the letter. A cut needs no letter and comes with the
next renewal. Renewal by invoice asks `price_for`; a card subscription gets the new price in Stripe a few days
before that renewal (`apply_due_card_prices`, daily job), so both count the same way.
"""
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Optional

from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.logger import logger
from app.api.core.notification_outbox import enqueue_notification
from app.api.core.notification_transport import OutboundMessage
from app.api.core.staff_messages import FALLBACK, LANGS
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.subscription import Subscription
from app.db.models.subscription_plan import SubscriptionPlan
from app.db.models.subscription_price_lock import SubscriptionPriceLock
from app.db.models.user import User

NOTICE_DAYS = 60
NOTICE_KIND = "subscription_price_notice"
# Stripe gets the new price this long before the renewal that brings it
CARD_LEAD = timedelta(days=3)
LIVE = ("active", "pending_cancellation", "past_due")
CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, ROUND_HALF_UP)


def _currency(plan: SubscriptionPlan) -> str:
    return (plan.currency or "eur").upper()[:3]


def _lock(db: Session, user_id: int, plan_id: int) -> Optional[SubscriptionPriceLock]:
    return db.query(SubscriptionPriceLock).filter_by(user_id=user_id, plan_id=plan_id).first()


def _roll(lock: SubscriptionPriceLock, now: datetime) -> None:
    if lock.next_price is not None and lock.next_price_from is not None and now >= lock.next_price_from:
        lock.price, lock.next_price, lock.next_price_from = lock.next_price, None, None


def price_for(db: Session, user_id: int, plan: SubscriptionPlan, now: Optional[datetime] = None) -> Decimal:
    """What this payer pays for the plan now: their locked price, a told change once it is due, else the plan's."""
    lock = _lock(db, user_id, plan.id)
    if lock is None:
        return _money(plan.price)
    _roll(lock, now or utcnow())
    return _money(lock.price)


def lock_price(db: Session, user_id: int, plan: SubscriptionPlan, price=None) -> SubscriptionPriceLock:
    """Keep the price the payer pays from now on; an existing lock stays as it is. The caller commits."""
    lock = _lock(db, user_id, plan.id)
    if lock is None:
        lock = SubscriptionPriceLock(user_id=user_id, plan_id=plan.id, currency=_currency(plan),
                                     price=_money(plan.price if price is None else price))
        db.add(lock)
        db.flush()
    return lock


def _live_paid(db: Session, user_id: int, plan_id: int) -> Optional[Subscription]:
    return (db.query(Subscription)
            .filter(Subscription.user_id == user_id, Subscription.plan_id == plan_id, Subscription.is_trial.is_(False),
                    Subscription.status.in_(LIVE))
            .order_by(Subscription.current_period_end.desc().nullslast()).first())


def first_renewal_after(sub: Optional[Subscription], period_days: int, earliest: datetime) -> datetime:
    """The first renewal on or after `earliest`; without a running period the change starts at `earliest`."""
    if sub is None or sub.current_period_end is None or period_days <= 0:
        return earliest
    renewal = sub.current_period_end
    while renewal < earliest:
        renewal += timedelta(days=period_days)
    return renewal


def announce(db: Session, plan: SubscriptionPlan, new_price, now: Optional[datetime] = None) -> int:
    """The plan's price has just changed: tell every payer with another locked price. Returns the letters queued.
    The caller commits."""
    now = now or utcnow()
    new = _money(new_price)
    letters = 0
    for lock in db.query(SubscriptionPriceLock).filter(SubscriptionPriceLock.plan_id == plan.id).all():
        _roll(lock, now)
        if _money(lock.price) == new:
            lock.next_price = lock.next_price_from = None
            continue
        if lock.next_price is not None and _money(lock.next_price) == new:
            continue  # already told about this very price
        sub = _live_paid(db, lock.user_id, plan.id)
        if new < _money(lock.price):
            # a cut: no warning needed, it comes with the next renewal
            lock.next_price, lock.next_price_from = new, now
            continue
        start = first_renewal_after(sub, plan.period_days, now + timedelta(days=NOTICE_DAYS))
        lock.next_price, lock.next_price_from, lock.noticed_at = new, start, now
        if _queue_letter(db, lock, plan, start):
            letters += 1
    db.flush()
    return letters


# --- the letter ------------------------------------------------------------------------------------------

_TEXTS = {
    "en": ("Xtrix: the price of your plan changes on {date}",
           "Hello {name},\n\nthe price of the Xtrix plan \"{plan}\" changes from {old} to {new} {currency} a month.\n\n"
           "You pay the current price until {date}; the new one applies from the first renewal on that day. Nothing "
           "changes until then, and you can cancel the plan in \"Subscription\" at any time.\n\nBest regards,\n"
           "the Xtrix team"),
    "ru": ("Xtrix: цена вашего тарифа меняется с {date}",
           "Здравствуйте, {name}!\n\nЦена тарифа Xtrix «{plan}» меняется с {old} на {new} {currency} в месяц.\n\n"
           "До {date} вы платите прежнюю цену; новая действует с первого продления в этот день. До тех пор ничего "
           "не меняется, а тариф можно отменить в разделе «Подписка» в любой момент.\n\nС уважением,\nкоманда Xtrix"),
    "cs": ("Xtrix: cena vašeho tarifu se mění od {date}",
           "Dobrý den, {name},\n\ncena tarifu Xtrix „{plan}“ se mění z {old} na {new} {currency} měsíčně.\n\n"
           "Do {date} platíte dosavadní cenu; nová platí od prvního prodloužení v tento den. Do té doby se nic "
           "nemění a tarif můžete kdykoli zrušit v sekci „Předplatné“.\n\nS pozdravem,\ntým Xtrix"),
    "pl": ("Xtrix: cena Twojego planu zmienia się od {date}",
           "Dzień dobry, {name},\n\ncena planu Xtrix „{plan}” zmienia się z {old} na {new} {currency} miesięcznie.\n\n"
           "Do {date} płacisz dotychczasową cenę; nowa obowiązuje od pierwszego odnowienia w tym dniu. Do tego czasu "
           "nic się nie zmienia, a plan można anulować w sekcji „Subskrypcja” w dowolnej chwili.\n\nPozdrawiamy,\n"
           "zespół Xtrix"),
    "de": ("Xtrix: der Preis Ihres Tarifs ändert sich ab {date}",
           "Guten Tag {name},\n\nder Preis des Xtrix-Tarifs „{plan}“ ändert sich von {old} auf {new} {currency} "
           "im Monat.\n\nBis {date} zahlen Sie den bisherigen Preis; der neue gilt ab der ersten Verlängerung an "
           "diesem Tag. Bis dahin ändert sich nichts, und Sie können den Tarif jederzeit unter „Abonnement“ "
           "kündigen.\n\nMit freundlichen Grüßen\nIhr Xtrix-Team"),
}


def _queue_letter(db: Session, lock: SubscriptionPriceLock, plan: SubscriptionPlan, start: datetime) -> bool:
    from app.db.models.user_preferences import UserPreferences

    user = db.get(User, lock.user_id)
    if user is None or user.deleted_at is not None:
        return False
    prefs = db.query(UserPreferences).filter(UserPreferences.user_id == user.id).first()
    language = prefs.language if prefs and prefs.language in LANGS else FALLBACK
    email = (prefs.notification_email if prefs and prefs.notification_email else None) or user.email
    if not email:
        logger.warning(f"price change for user_id={user.id}: no e-mail to tell")
        return False
    day = start.replace(tzinfo=UTC).strftime("%d.%m.%Y")
    enqueue_notification(
        db, event_key=f"price:{lock.id}:{lock.next_price}:{day}"[:160], kind=NOTICE_KIND, recipient=email,
        user_id=user.id, language=language,
        payload={"name": user.full_name or "", "plan": plan.name, "old_price": str(_money(lock.price)),
                 "new_price": str(_money(lock.next_price)), "currency": lock.currency, "from": day})
    return True


def render(row: NotificationOutbox) -> OutboundMessage:
    subject, body = _TEXTS[row.language if row.language in _TEXTS else FALLBACK]
    p = row.payload or {}
    values = {"name": p.get("name") or "", "plan": p.get("plan") or "", "old": p.get("old_price") or "",
              "new": p.get("new_price") or "", "currency": p.get("currency") or "", "date": p.get("from") or ""}
    return OutboundMessage(channel="email", recipient=row.recipient, subject=subject.format(**values),
                           text=body.format(**values))


# --- card renewals --------------------------------------------------------------------------------------

def _stripe_modify(external_id: str, amount_minor: int, currency: str, interval: str) -> None:
    import stripe

    from app.api.core.config import settings

    stripe.api_key = settings.stripe_api_key
    remote = stripe.Subscription.retrieve(external_id)
    item = remote["items"]["data"][0]
    product = item["price"]["product"]
    stripe.Subscription.modify(external_id, proration_behavior="none", items=[{
        "id": item["id"],
        "price_data": {"currency": currency, "product": product, "unit_amount": amount_minor,
                       "recurring": {"interval": interval}},
    }])


def interval_of(plan: SubscriptionPlan) -> str:
    return "year" if (plan.period_days or 30) >= 365 else "month"


def apply_due_card_prices(db: Session, *, modify: Callable[[str, int, str, str], None] = _stripe_modify,
                          now: Optional[datetime] = None) -> dict:
    """Give Stripe the told price shortly before the renewal that brings it. The caller's session is committed."""
    now = now or utcnow()
    stats = {"changed": 0, "failed": 0}
    locks = db.query(SubscriptionPriceLock).filter(SubscriptionPriceLock.next_price.isnot(None)).all()
    for lock in locks:
        plan = db.get(SubscriptionPlan, lock.plan_id)
        sub = (db.query(Subscription)
               .filter(Subscription.user_id == lock.user_id, Subscription.plan_id == lock.plan_id,
                       Subscription.provider == "stripe", Subscription.status.in_(LIVE),
                       Subscription.external_id.isnot(None))
               .order_by(Subscription.current_period_end.desc().nullslast()).first())
        if plan is None or sub is None or sub.current_period_end is None:
            continue
        renewal = sub.current_period_end
        if renewal < lock.next_price_from or renewal - now > CARD_LEAD:
            continue
        amount = int((_money(lock.next_price) * 100).to_integral_value())
        try:
            modify(sub.external_id, amount, lock.currency.lower(), interval_of(plan))
        except Exception as exc:  # Stripe trouble: try again tomorrow, the renewal is still ahead
            logger.error(f"price change for subscription {sub.id} failed: {exc}")
            stats["failed"] += 1
            continue
        lock.price, lock.next_price, lock.next_price_from = lock.next_price, None, None
        stats["changed"] += 1
    db.commit()
    return stats


def run_scheduled() -> dict:
    from app.api.core.config import settings
    from app.db.session import SessionLocal

    if not settings.stripe_api_key:
        return {"skipped": "stripe_not_configured"}
    db = SessionLocal()
    try:
        return apply_due_card_prices(db)
    finally:
        db.close()
