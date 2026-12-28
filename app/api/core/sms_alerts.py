"""Tell the owner when the salon's prepaid SMS run low and when they run out (XT-1230).

At a fifth of the level the last top-up brought, and at zero - each once per top-up, the way delivery alerts go:
the Xtrix bot when the owner linked a chat, e-mail otherwise. The same job returns the parts of messages a dead
worker left behind.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import func, or_, update
from sqlalchemy.orm import Session

from app.api.core import notify, sms_balance, telegram_bot
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.logger import logger
from app.api.core.permissions import salon_owner_clause
from app.api.core.sent_log import mark_sent, was_sent
from app.api.core.staff_messages import FALLBACK, LANGS, contact_for
from app.db.models.business import Business
from app.db.models.sms_balance import SmsBalance, SmsLedger
from app.db.models.user import User

KIND = "sms_balance_alert"
# low: a fifth of the last top-up's level or less
LOW_SHARE = 5

TEXTS = {
    "en": ("Xtrix: SMS are running low", "{salon}: {left} SMS left.",
           "Xtrix: no SMS left", "{salon}: the prepaid SMS have run out.",
           "Without SMS clients get their messages by e-mail and Telegram only. Buy a pack: {link}"),
    "ru": ("Xtrix: SMS заканчиваются", "{salon}: осталось SMS: {left}.",
           "Xtrix: SMS закончились", "{salon}: оплаченные SMS закончились.",
           "Без SMS клиенты получают сообщения только по почте и в Telegram. Купить пакет: {link}"),
    "cs": ("Xtrix: SMS docházejí", "{salon}: zbývá SMS: {left}.",
           "Xtrix: SMS došly", "{salon}: předplacené SMS došly.",
           "Bez SMS dostávají klienti zprávy jen e-mailem a přes Telegram. Koupit balíček: {link}"),
    "pl": ("Xtrix: kończą się SMS-y", "{salon}: pozostało SMS-ów: {left}.",
           "Xtrix: SMS-y się skończyły", "{salon}: opłacone SMS-y się skończyły.",
           "Bez SMS-ów klienci dostają wiadomości tylko e-mailem i przez Telegram. Kup pakiet: {link}"),
    "de": ("Xtrix: SMS gehen zur Neige", "{salon}: noch {left} SMS übrig.",
           "Xtrix: keine SMS mehr", "{salon}: Die bezahlten SMS sind aufgebraucht.",
           "Ohne SMS erhalten Kunden Nachrichten nur per E-Mail und Telegram. Paket kaufen: {link}"),
}


def is_low(left: int, level: int) -> bool:
    return level > 0 and left * LOW_SHARE <= level


def render(lang: str, salon: str, reason: str, left: int, link: str) -> tuple[str, str]:
    low_subject, low_text, empty_subject, empty_text, advice = TEXTS[lang if lang in LANGS else FALLBACK]
    subject, text = (low_subject, low_text) if reason == "low" else (empty_subject, empty_text)
    return subject, f"{text.format(salon=salon, left=left)}\n{advice.format(link=link)}"


def _tell(db: Session, business: Business, owner: User, reason: str, left: int, top_up: int) -> Optional[bool]:
    """True - told now, None - told before or nowhere to write, False - try again later."""
    key = f"{business.id}:{reason}:{top_up}:{owner.id}"
    if was_sent(db, KIND, key):
        return None
    contact = contact_for(db, owner)
    subject, body = render(contact.language, business.name, reason, left,
                           f"{settings.frontend_url.rstrip('/')}/app/subscription?tab=messaging")
    link = telegram_bot.link_of(db, owner.id)
    if link is not None:
        telegram_bot.queue_message(db, link.chat_id, f"{subject}\n\n{body}", key=f"{KIND}:{key}", user_id=owner.id,
                                   language=contact.language)
        db.commit()
    elif not contact.email:
        return None
    elif not notify._send_email(contact.email, subject, body):
        return False
    mark_sent(db, KIND, key)
    return True


def _warn(db: Session, balance: SmsBalance, now: datetime) -> int:
    business = db.get(Business, balance.business_id)
    left, level = balance.parts_left, balance.full_level
    if business is None or business.deleted_at is not None or sms_balance.own_account(db, business.id):
        return 0
    reason = "empty" if left == 0 else "low"
    top_up = db.query(func.max(SmsLedger.id)).filter(
        SmsLedger.business_id == business.id, SmsLedger.kind.in_(("purchase", "gift", "grant"))).scalar() or 0
    owners = db.query(User).filter(salon_owner_clause(business.id), User.role == "business_owner",
                                   User.deleted_at.is_(None)).all()
    told = [_tell(db, business, owner, reason, left, top_up) for owner in owners]
    if False not in told:
        # nothing left covers "running low" too. A top-up that came meanwhile keeps its clean slate
        stamps = {"low_warned_at": func.coalesce(SmsBalance.low_warned_at, now)}
        if reason == "empty":
            stamps["empty_warned_at"] = now
        db.execute(update(SmsBalance).where(SmsBalance.business_id == business.id, SmsBalance.full_level == level,
                                            SmsBalance.parts_left <= left).values(**stamps)
                   .execution_options(synchronize_session=False))
        db.commit()
    return told.count(True)


def run(db: Session, now: Optional[datetime] = None) -> int:
    """Warn the owners of salons whose SMS run out; returns how many warnings went out."""
    now = now or utcnow()
    due = [row for (row,) in db.query(SmsBalance.business_id).filter(
        SmsBalance.full_level > 0, SmsBalance.parts_left * LOW_SHARE <= SmsBalance.full_level,
        or_((SmsBalance.parts_left > 0) & SmsBalance.low_warned_at.is_(None),
            (SmsBalance.parts_left == 0) & SmsBalance.empty_warned_at.is_(None))).all()]
    sent = 0
    for business_id in due:
        try:
            balance = db.get(SmsBalance, business_id, populate_existing=True)
            if balance is not None and is_low(balance.parts_left, balance.full_level):
                sent += _warn(db, balance, now)
        except Exception as exc:  # one salon's trouble must not stop the others
            db.rollback()
            logger.error("SMS balance warning failed for business %s: %s", business_id, type(exc).__name__)
    return sent


def run_scheduled() -> dict[str, int]:
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        settled = sms_balance.settle_dropped(db, utcnow())
        db.commit()
        return {"settled": settled, "warned": run(db)}
    finally:
        db.close()
