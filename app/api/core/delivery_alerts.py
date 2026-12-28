"""Tell the owner right away when the salon's messages stop going out (W13).

The morning digest counts failed messages once a day; this job looks at the outbox every round and alerts on two
signals:

- the last RUN messages of a channel (in the last day) all failed or came back undelivered from the operator;
- the provider refused the salon's key or token (HTTP 401/403, a dead Telegram token, an SMTP login error) -
  told at the first attempt, because retrying never fixes it.

Our own refusals (pilot mode, test contacts, a channel the salon doesn't have) are not delivery failures, and a
single bad number or a client who blocked the bot never makes a run on its own: one delivered message breaks it.

One alert per salon, channel and reason a day in the salon's time zone (sent log). Owners with a chat linked to the
Xtrix bot get it there, the rest by e-mail. The Xtrix bot's own messages (no business) are not watched here.
"""
import re
from datetime import UTC, datetime, timedelta
from typing import Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.core import notify, sms_balance, telegram_bot
from app.api.core.availability import salon_zone
from app.api.core.clock import utcnow
from app.api.core.logger import logger
from app.api.core.permissions import salon_owner_clause
from app.api.core.sent_log import mark_sent, was_sent
from app.api.core.staff_messages import FALLBACK, LANGS, contact_for
from app.db.models.business import Business
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.user import User

KIND = "delivery_alert"
RUN = 5
WINDOW = timedelta(days=1)
# a refused key is fresh news only for a while; older ones were told (or the key was replaced) already
KEY_WINDOW = timedelta(hours=2)
WATCHED = ("email", "sms", "whatsapp", "telegram")
NAMES = {"email": "E-mail", "sms": "SMS", "whatsapp": "WhatsApp", "telegram": "Telegram"}
# our decisions, not the provider's: they say nothing about delivery
NOT_A_FAILURE = {"pilot_delivery_disabled", "test_contact", "unsupported_channel", "email_recipient_not_allowed",
                 "email_recipient_reserved_domain", "channel_keys_unavailable", "visit_changed", "lease_expired"}
_DEAD_KEY = re.compile(
    r"^(?:(?:twilio|bulkgate|telegram|expo)_http:(?:401|403)|telegram_http:404|smtp_error:SMTPAuthenticationError"
    r"|bulkgate:[a-z_]*(?:auth|credential|identity|token|key)[a-z_]*)$")

TEXTS = {
    "en": ("Xtrix: {channel} messages are not going out",
           "{salon}: the last {count} {channel} messages to clients were not delivered.",
           "Xtrix: {channel} refused the salon's key",
           "{salon}: {channel} refused the key saved in Xtrix, messages to clients are not going out.",
           "Check the channel in Business → Salon channels; clients may be missing reminders."),
    "ru": ("Xtrix: сообщения {channel} не уходят",
           "{salon}: последние {count} сообщений клиентам через {channel} не доставлены.",
           "Xtrix: {channel} не принимает ключ салона",
           "{salon}: {channel} отклоняет ключ, сохранённый в Xtrix, сообщения клиентам не уходят.",
           "Проверьте канал в «Бизнес → Каналы салона»: клиенты могут не получать напоминания."),
    "cs": ("Xtrix: zprávy {channel} neodcházejí",
           "{salon}: posledních {count} zpráv klientům přes {channel} nebylo doručeno.",
           "Xtrix: {channel} odmítá klíč salonu",
           "{salon}: {channel} odmítá klíč uložený v Xtrixu, zprávy klientům neodcházejí.",
           "Zkontrolujte kanál v Podnikání → Kanály salonu, klientům možná nechodí připomínky."),
    "pl": ("Xtrix: wiadomości {channel} nie wychodzą",
           "{salon}: ostatnie {count} wiadomości do klientów przez {channel} nie zostały dostarczone.",
           "Xtrix: {channel} odrzuca klucz salonu",
           "{salon}: {channel} odrzuca klucz zapisany w Xtrix, wiadomości do klientów nie wychodzą.",
           "Sprawdź kanał w Biznes → Kanały salonu, klienci mogą nie dostawać przypomnień."),
    "de": ("Xtrix: {channel}-Nachrichten gehen nicht raus",
           "{salon}: Die letzten {count} {channel}-Nachrichten an Kunden wurden nicht zugestellt.",
           "Xtrix: {channel} lehnt den Schlüssel des Salons ab",
           "{salon}: {channel} lehnt den in Xtrix gespeicherten Schlüssel ab, Nachrichten an Kunden gehen nicht raus.",
           "Prüfen Sie den Kanal unter Geschäft → Salon-Kanäle, Kunden bekommen womöglich keine Erinnerungen."),
}


def _failed(row) -> bool:
    if row.delivery_status == "undelivered":
        return True
    return row.status == "failed" and (row.last_error or "") not in NOT_A_FAILURE


def _dead_key(error: Optional[str]) -> bool:
    return bool(error and _DEAD_KEY.match(error))


def problems(db: Session, business_id: int, now: datetime) -> list[tuple[str, str]]:
    """(channel, reason) pairs worth telling the owner now: reason is "run" or "key"."""
    found = []
    for channel in WATCHED:
        base = db.query(NotificationOutbox).filter(NotificationOutbox.business_id == business_id,
                                                   NotificationOutbox.channel == channel)
        refused = base.filter(NotificationOutbox.updated_at >= now - KEY_WINDOW,
                              # a refused key of the platform's own SMS account is ours to fix, not the salon's
                              NotificationOutbox.provider.is_distinct_from(sms_balance.PROVIDER),
                              NotificationOutbox.last_error.isnot(None)).with_entities(NotificationOutbox.last_error)
        if any(_dead_key(error) for (error,) in refused.distinct().all()):
            found.append((channel, "key"))
            continue
        # finished messages only: sent (maybe with an operator report) or failed for good
        last = (base.filter(NotificationOutbox.updated_at >= now - WINDOW,
                            or_(NotificationOutbox.status.in_(("sent", "failed")),
                                NotificationOutbox.delivery_status.isnot(None)))
                .order_by(NotificationOutbox.updated_at.desc(), NotificationOutbox.id.desc()).limit(RUN).all())
        if len(last) == RUN and all(_failed(row) for row in last):
            found.append((channel, "run"))
    return found


def render(lang: str, salon: str, channel: str, reason: str) -> tuple[str, str]:
    run_subject, run_text, key_subject, key_text, advice = TEXTS[lang if lang in LANGS else FALLBACK]
    name = NAMES[channel]
    subject, text = (key_subject, key_text) if reason == "key" else (run_subject, run_text)
    return subject.format(channel=name), f"{text.format(salon=salon, channel=name, count=RUN)}\n{advice}"


def run(db: Session, now: Optional[datetime] = None) -> int:
    """Alert the owners of salons whose messages stopped going out; returns how many alerts went out."""
    now = now or utcnow()
    since = now - WINDOW
    sent = 0
    business_ids = [b for (b,) in db.query(NotificationOutbox.business_id).filter(
        NotificationOutbox.business_id.isnot(None), NotificationOutbox.updated_at >= since).distinct().all()]
    for business_id in business_ids:
        try:
            business = db.get(Business, business_id)
            if business is None or business.deleted_at is not None:
                continue
            found = problems(db, business_id, now)
            if not found:
                continue
            day = now.replace(tzinfo=UTC).astimezone(salon_zone(business.timezone or "UTC")).date().isoformat()
            owners = db.query(User).filter(salon_owner_clause(business_id), User.role == "business_owner",
                                           User.deleted_at.is_(None)).all()
            for channel, reason in found:
                for owner in owners:
                    key = f"{business_id}:{channel}:{reason}:{owner.id}:{day}"
                    if was_sent(db, KIND, key):
                        continue
                    contact = contact_for(db, owner)
                    subject, body = render(contact.language, business.name, channel, reason)
                    link = telegram_bot.link_of(db, owner.id)
                    if link is not None:
                        telegram_bot.queue_message(db, link.chat_id, f"{subject}\n\n{body}", key=f"{KIND}:{key}",
                                                   user_id=owner.id, language=contact.language)
                        db.commit()
                    elif not contact.email or not notify._send_email(contact.email, subject, body):
                        continue
                    mark_sent(db, KIND, key)
                    sent += 1
        except Exception as exc:  # one salon's trouble must not stop the others
            db.rollback()
            logger.error(f"Delivery alert failed for business {business_id}: {exc}")
    return sent


def run_scheduled() -> int:
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        return run(db)
    finally:
        db.close()
