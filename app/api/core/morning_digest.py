"""The owners' morning digest (R11).

Off by default. At the hour the salon picked, in its own time zone, each owner gets one message a day: today's
visits and how many are not confirmed by the client, yesterday's no-shows and revenue (completed visits, per
currency), products below their minimum and messages that failed to go out in the last day. By e-mail, or through
the Xtrix Telegram bot when the owner linked a chat (otherwise e-mail). The sent log keeps it to once a day.
"""
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.core import notify, telegram_bot
from app.api.core.availability import salon_zone
from app.api.core.clock import utcnow
from app.api.core.logger import logger
from app.api.core.permissions import salon_owner_clause
from app.api.core.sent_log import mark_sent, was_sent
from app.api.core.staff_messages import FALLBACK, LANGS, contact_for
from app.db.models.business import Business
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.product import Product
from app.db.models.user import User
from app.db.models.visit import Visit

KIND = "morning_digest"


def _utc_day(day: date, zone) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC).replace(tzinfo=None)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone).astimezone(UTC).replace(tzinfo=None)
    return start, end


def build(db: Session, business: Business, today: date) -> dict:
    zone = salon_zone(business.timezone or "UTC")
    day_start, day_end = _utc_day(today, zone)
    past_start, past_end = _utc_day(today - timedelta(days=1), zone)
    live = (Visit.business_id == business.id, Visit.deleted_at.is_(None))
    today_rows = db.query(Visit.client_confirmed_at).filter(
        *live, Visit.date_start >= day_start, Visit.date_start < day_end,
        or_(Visit.status.is_(None), Visit.status.notin_(("cancelled", "no_show")))).all()
    yesterday = db.query(Visit.status, Visit.price, Visit.currency_snapshot).filter(
        *live, Visit.date_start >= past_start, Visit.date_start < past_end).all()
    revenue: dict[str, Decimal] = defaultdict(Decimal)
    for status, price, currency in yesterday:
        if status == "completed" and price:
            revenue[currency or (business.currency or "EUR")] += Decimal(str(price))
    low_stock = db.query(Product.id).filter(Product.business_id == business.id, Product.is_active.is_(True),
                                            Product.quantity <= Product.min_quantity, Product.min_quantity > 0).count()
    undelivered = db.query(NotificationOutbox.id).filter(
        NotificationOutbox.business_id == business.id, NotificationOutbox.status == "failed",
        NotificationOutbox.updated_at >= day_start - timedelta(days=1)).count()
    return {
        "visits_today": len(today_rows),
        "unconfirmed_today": sum(1 for (confirmed,) in today_rows if confirmed is None),
        "no_shows_yesterday": sum(1 for status, *_ in yesterday if status == "no_show"),
        "revenue_yesterday": [{"currency": code, "amount": str(amount.quantize(Decimal("0.01")))}
                              for code, amount in sorted(revenue.items())],
        "low_stock": low_stock,
        "undelivered": undelivered,
    }


TEXTS = {
    "en": ("Good morning from {salon}", "Today: {visits} visits, {unconfirmed} not confirmed by the client",
           "Yesterday: revenue {revenue}, no-shows {no_shows}", "Products below minimum: {low_stock}",
           "Messages that did not go out: {undelivered}", "nothing"),
    "ru": ("Доброе утро, {salon}", "Сегодня: визитов {visits}, не подтверждено клиентом {unconfirmed}",
           "Вчера: выручка {revenue}, неявок {no_shows}", "Товаров ниже минимума: {low_stock}",
           "Не доставлено сообщений: {undelivered}", "нет"),
    "cs": ("Dobré ráno, {salon}", "Dnes: návštěv {visits}, klientem nepotvrzeno {unconfirmed}",
           "Včera: tržby {revenue}, nedostavení {no_shows}", "Zboží pod minimem: {low_stock}",
           "Nedoručené zprávy: {undelivered}", "nic"),
    "pl": ("Dzień dobry, {salon}", "Dziś: wizyt {visits}, niepotwierdzonych przez klienta {unconfirmed}",
           "Wczoraj: przychód {revenue}, nieobecności {no_shows}", "Produkty poniżej minimum: {low_stock}",
           "Niedostarczone wiadomości: {undelivered}", "brak"),
    "de": ("Guten Morgen, {salon}", "Heute: {visits} Termine, {unconfirmed} vom Kunden nicht bestätigt",
           "Gestern: Umsatz {revenue}, Nichterscheinen {no_shows}", "Produkte unter Minimum: {low_stock}",
           "Nicht zugestellte Nachrichten: {undelivered}", "keiner"),
}


def render(lang: str, salon: str, facts: dict) -> tuple[str, str]:
    title, today, yesterday, stock, failed, nothing = TEXTS[lang if lang in LANGS else FALLBACK]
    revenue = ", ".join(f"{row['amount']} {row['currency']}" for row in facts["revenue_yesterday"]) or nothing
    lines = [today.format(visits=facts["visits_today"], unconfirmed=facts["unconfirmed_today"]),
             yesterday.format(revenue=revenue, no_shows=facts["no_shows_yesterday"])]
    if facts["low_stock"]:
        lines.append(stock.format(low_stock=facts["low_stock"]))
    if facts["undelivered"]:
        lines.append(failed.format(undelivered=facts["undelivered"]))
    subject = title.format(salon=salon)
    return subject, subject + "\n\n" + "\n".join(f"- {line}" for line in lines)


def run(db: Session, now: Optional[datetime] = None) -> int:
    """Send what is due; returns how many digests went out (or were queued for Telegram)."""
    now = now or utcnow()
    sent = 0
    for business in db.query(Business).filter(Business.morning_digest_enabled.is_(True),
                                              Business.deleted_at.is_(None)).all():
        local = now.replace(tzinfo=UTC).astimezone(salon_zone(business.timezone or "UTC"))
        if local.hour < business.morning_digest_hour:
            continue
        try:
            facts = None
            owners = db.query(User).filter(salon_owner_clause(business.id), User.role == "business_owner",
                                           User.deleted_at.is_(None)).all()
            for owner in owners:
                key = f"{business.id}:{owner.id}:{local.date().isoformat()}"
                if was_sent(db, KIND, key):
                    continue
                facts = facts or build(db, business, local.date())
                contact = contact_for(db, owner)
                subject, body = render(contact.language, business.name, facts)
                link = telegram_bot.link_of(db, owner.id) if business.morning_digest_channel == "telegram" else None
                if link is not None:
                    telegram_bot.queue_message(db, link.chat_id, body, key=f"digest:{key}", user_id=owner.id,
                                               language=contact.language)
                elif not contact.email or not notify._send_email(contact.email, subject, body):
                    continue
                mark_sent(db, KIND, key)
                sent += 1
        except Exception as exc:  # one salon's trouble must not stop the others
            db.rollback()
            logger.error(f"Morning digest failed for business {business.id}: {exc}")
    return sent


def run_scheduled() -> int:
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        return run(db)
    finally:
        db.close()
