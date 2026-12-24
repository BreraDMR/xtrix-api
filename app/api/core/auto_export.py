"""D10 (23.12): the salon's data to its owners on a schedule, so they always keep a copy outside Xtrix.

Plan D10: every 24, 12 or 6 hours is free; 4 hours and 15 minutes are paid and for now refused with the plan's
wording. The salon switches it on (feature `auto_export`, off by default; interval and channel in the feature
row's config, no migration). Nothing leaves until the platform switch AUTO_EXPORT_DELIVERY_ENABLED is on: the
salon's whole client base going to a mailbox is hard to take back (CLAUDE.md, duty exception p. 6).

What goes: the salon export of R12 as a zip, without the files and without health data (questionnaire answers
and attachments, medical profiles, work photos) - those stay in Xtrix and come only with the export by hand.
Where: to every owner, through the Xtrix Telegram bot when the owner linked a chat and picked Telegram,
otherwise by e-mail. Too big for an attachment - a note to download it in Xtrix instead. The sent log keeps it
to once per interval slot; a failed delivery is tried again on the next round.
"""
from datetime import UTC, datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.api.core import audit_service, salon_exit, telegram_bot
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.logger import logger
from app.api.core.notification_transport import Attachment, OutboundMessage, get_notification_transport
from app.api.core.permissions import salon_owner_clause
from app.api.core.sent_log import mark_sent, was_sent
from app.api.core.staff_messages import FALLBACK, LANGS, contact_for
from app.db.models.business import Business
from app.db.models.business_feature import BusinessFeature
from app.db.models.notification_log import NotificationLog
from app.db.models.user import User

KIND = "auto_export"
FEATURE = "auto_export"
FREE_INTERVALS = (1440, 720, 360)
PAID_INTERVALS = (240, 15)
CHANNELS = ("email", "telegram")
DEFAULTS = {"interval_minutes": 1440, "channel": "email"}
# what the usual mailboxes and the bot accept, with room for the e-mail's own encoding
MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024
HEALTH_TABLES = frozenset({"medical_profiles", "questionnaire_responses", "questionnaire_attachments",
                           "visit_photos"})


def config_of(row: Optional[BusinessFeature]) -> dict:
    stored = dict(row.config or {}) if row is not None else {}
    interval = stored.get("interval_minutes")
    channel = stored.get("channel")
    return {
        "interval_minutes": interval if interval in FREE_INTERVALS else DEFAULTS["interval_minutes"],
        "channel": channel if channel in CHANNELS else DEFAULTS["channel"],
    }


def last_sent_at(db: Session, business_id: int) -> Optional[datetime]:
    row = (db.query(NotificationLog.created_at)
           .filter(NotificationLog.kind == KIND, NotificationLog.key.like(f"{business_id}:%"))
           .order_by(NotificationLog.created_at.desc()).first())
    return row[0] if row else None


TEXTS = {
    "en": ("Xtrix: data export of {salon}",
           "The scheduled export of {salon} is attached: one CSV table per file in a zip. Questionnaire "
           "answers, medical data and files are not included - download them in Xtrix if you need them.",
           "The scheduled export of {salon} is too big to attach. Download it in Xtrix: Settings - "
           "Leave Xtrix - Download all data."),
    "ru": ("Xtrix: выгрузка данных {salon}",
           "Во вложении — выгрузка {salon} по расписанию: zip, по таблице CSV в файле. Ответов анкет, медданных "
           "и файлов в ней нет — при необходимости скачайте их в Xtrix.",
           "Выгрузка {salon} по расписанию слишком большая для вложения. Скачайте её в Xtrix: Настройки — "
           "«Уйти из Xtrix» — «Скачать все данные»."),
    "cs": ("Xtrix: export dat {salon}",
           "V příloze je pravidelný export {salon}: zip, v každém souboru jedna tabulka CSV. Odpovědi z dotazníků, "
           "zdravotní údaje a soubory v něm nejsou - v případě potřeby si je stáhněte v Xtrix.",
           "Pravidelný export {salon} je na přílohu příliš velký. Stáhněte si ho v Xtrix: Nastavení - "
           "Odejít z Xtrix - Stáhnout všechna data."),
    "pl": ("Xtrix: eksport danych {salon}",
           "W załączniku eksport {salon} według harmonogramu: zip, jedna tabela CSV w każdym pliku. Odpowiedzi "
           "z ankiet, dane medyczne i pliki nie są w nim zawarte - w razie potrzeby pobierz je w Xtrix.",
           "Eksport {salon} według harmonogramu jest za duży na załącznik. Pobierz go w Xtrix: Ustawienia - "
           "Odejdź z Xtrix - Pobierz wszystkie dane."),
    "de": ("Xtrix: Datenexport von {salon}",
           "Im Anhang der geplante Export von {salon}: ein Zip mit einer CSV-Tabelle pro Datei. Antworten aus "
           "Fragebögen, Gesundheitsdaten und Dateien sind nicht enthalten - laden Sie sie bei Bedarf in Xtrix herunter.",
           "Der geplante Export von {salon} ist zu groß für einen Anhang. Laden Sie ihn in Xtrix herunter: "
           "Einstellungen - Xtrix verlassen - Alle Daten herunterladen."),
}


def _texts(lang: str, salon: str) -> tuple[str, str, str]:
    subject, attached, too_big = TEXTS[lang if lang in LANGS else FALLBACK]
    return subject.format(salon=salon), attached.format(salon=salon), too_big.format(salon=salon)


def _archive(db: Session, business_id: int) -> bytes:
    spooled = salon_exit.export_zip(db, business_id, include_files=False, skip=HEALTH_TABLES)
    try:
        return spooled.read()
    finally:
        spooled.close()


def run(db: Session, now: Optional[datetime] = None) -> int:
    """Send what is due; returns how many exports reached an owner."""
    if not settings.auto_export_delivery_enabled:
        return 0
    now = now or utcnow()
    minutes = int(now.replace(tzinfo=UTC).timestamp() // 60)
    sent = 0
    rows = (db.query(BusinessFeature, Business)
            .join(Business, Business.id == BusinessFeature.business_id)
            .filter(BusinessFeature.key == FEATURE, BusinessFeature.enabled.is_(True), Business.deleted_at.is_(None))
            .all())
    transport = get_notification_transport()
    for feature_row, business in rows:
        config = config_of(feature_row)
        slot = minutes // config["interval_minutes"]
        try:
            content = None
            owners = db.query(User).filter(salon_owner_clause(business.id), User.role == "business_owner",
                                           User.deleted_at.is_(None)).order_by(User.id).all()
            for owner in owners:
                key = f"{business.id}:{owner.id}:{config['interval_minutes']}:{slot}"
                if was_sent(db, KIND, key):
                    continue
                content = content if content is not None else _archive(db, business.id)
                contact = contact_for(db, owner)
                subject, attached_text, too_big_text = _texts(contact.language, business.name)
                fits = len(content) <= MAX_ATTACHMENT_BYTES
                attachments = (Attachment(f"xtrix-salon-{business.id}-{now:%Y%m%d-%H%M}.zip", "application/zip",
                                          content),) if fits else ()
                text = attached_text if fits else too_big_text
                link = telegram_bot.link_of(db, owner.id) if config["channel"] == "telegram" else None
                if link is not None:
                    message = OutboundMessage("telegram", str(link.chat_id), text, attachments=attachments)
                elif contact.email:
                    message = OutboundMessage("email", contact.email, text, subject=subject, attachments=attachments)
                else:
                    continue
                result = transport.send(message)
                if result.status not in ("sent", "captured"):
                    logger.warning("Auto export for business %s not delivered: %s", business.id, result.error)
                    continue
                audit_service.record_event(
                    db, action="business.auto_export_sent", entity_type="business", entity_id=business.id,
                    business_id=business.id,
                    changes={"channel": message.channel, "size_bytes": len(content), "attached": fits,
                             "owner_user_id": owner.id},
                    actor_name="system", actor_role="system")
                mark_sent(db, KIND, key)   # commits the journal row too
                sent += 1
        except Exception as exc:  # one salon's trouble must not stop the others
            db.rollback()
            logger.error("Auto export failed for business %s: %s", business.id, type(exc).__name__)
    return sent


def run_scheduled() -> int:
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        return run(db)
    finally:
        db.close()
