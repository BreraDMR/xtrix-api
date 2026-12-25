"""The letter after an owner cancels the Xtrix subscription (W14).

"I cancelled and was still charged" is a common complaint about salon software; the letter says in writing that
the plan is cancelled, that no more charges will come and until when the account keeps working. It goes through the
outbox like the other account letters (no business, so no salon setting can hold it back), in the payer's
language, to their notification e-mail when they set one. Billing letters go out even with e-mail notifications
off: they are a receipt, not a notification.

One letter per cancellation: a repeated click queues the same event key; a cancellation after a reactivation is
a new one.
"""
from datetime import UTC
from typing import Optional

from sqlalchemy.orm import Session

from app.api.core.availability import salon_zone
from app.api.core.notification_outbox import enqueue_notification
from app.api.core.notification_transport import OutboundMessage
from app.api.core.staff_messages import FALLBACK, LANGS
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.subscription import Subscription
from app.db.models.user import User

KIND = "subscription_cancelled"

_TEXTS = {
    "en": ("Your Xtrix subscription is cancelled",
           "Hello {name},\n\nyour Xtrix subscription is cancelled. No more charges will be made.\n",
           "Your account keeps working until {until}; after that the data stays with us and you can renew the plan "
           "in \"Subscription\" at any time.",
           "Access to the paid features has ended today; you can renew the plan in \"Subscription\" at any time.",
           "\n\nDid not cancel it yourself? Just reply to this e-mail.\n\nBest regards,\nthe Xtrix team"),
    "ru": ("Подписка Xtrix отменена",
           "Здравствуйте, {name}!\n\nВаша подписка Xtrix отменена. Списаний больше не будет.\n",
           "Аккаунт работает до {until}; после этого данные сохранятся, а тариф можно продлить в разделе "
           "«Подписка» в любой момент.",
           "Доступ закрыт с сегодняшнего дня; тариф можно продлить в разделе «Подписка» в любой момент.",
           "\n\nОтменяли не вы? Просто ответьте на это письмо.\n\nС уважением,\nкоманда Xtrix"),
    "cs": ("Předplatné Xtrix je zrušeno",
           "Dobrý den, {name},\n\nvaše předplatné Xtrix je zrušeno. Další platby už strhávat nebudeme.\n",
           "Účet funguje do {until}; potom data zůstanou uložena a tarif můžete kdykoli obnovit v sekci "
           "„Předplatné“.",
           "Přístup k placeným funkcím dnes skončil; tarif můžete kdykoli obnovit v sekci „Předplatné“.",
           "\n\nNerušili jste ho vy? Stačí odpovědět na tento e-mail.\n\nS pozdravem,\ntým Xtrix"),
    "pl": ("Subskrypcja Xtrix została anulowana",
           "Dzień dobry, {name},\n\nsubskrypcja Xtrix została anulowana. Nie pobierzemy już żadnych opłat.\n",
           "Konto działa do {until}; potem dane zostają u nas, a plan można odnowić w sekcji „Subskrypcja” "
           "w dowolnej chwili.",
           "Dostęp do płatnych funkcji zakończył się dzisiaj; plan można odnowić w sekcji „Subskrypcja” "
           "w dowolnej chwili.",
           "\n\nTo nie Państwo anulowali? Wystarczy odpowiedzieć na tę wiadomość.\n\nPozdrawiamy,\nzespół Xtrix"),
    "de": ("Ihr Xtrix-Abonnement ist gekündigt",
           "Guten Tag {name},\n\nIhr Xtrix-Abonnement ist gekündigt. Es werden keine weiteren Zahlungen abgebucht.\n",
           "Ihr Konto funktioniert bis {until}; danach bleiben die Daten erhalten und Sie können den Tarif jederzeit "
           "unter „Abonnement“ verlängern.",
           "Der Zugang zu den kostenpflichtigen Funktionen endete heute; Sie können den Tarif jederzeit unter "
           "„Abonnement“ verlängern.",
           "\n\nSie haben nicht selbst gekündigt? Antworten Sie einfach auf diese E-Mail.\n\nMit freundlichen Grüßen\n"
           "Ihr Xtrix-Team"),
}


def _recipient(db: Session, user: User) -> tuple[Optional[str], str]:
    from app.db.models.user_preferences import UserPreferences

    prefs = db.query(UserPreferences).filter(UserPreferences.user_id == user.id).first()
    language = prefs.language if prefs and prefs.language in LANGS else FALLBACK
    return (prefs.notification_email if prefs and prefs.notification_email else None) or user.email, language


def _until(db: Session, user: User, sub: Subscription) -> Optional[str]:
    """The last day the account works, in the salon's zone; None when access ended now."""
    if not sub.cancel_at_period_end or not sub.current_period_end:
        return None
    zone = "UTC"
    if user.business_id:
        from app.db.models.business import Business
        zone = db.query(Business.timezone).filter(Business.id == user.business_id).scalar() or "UTC"
    return sub.current_period_end.replace(tzinfo=UTC).astimezone(salon_zone(zone)).strftime("%d.%m.%Y")


def queue(db: Session, sub: Subscription) -> Optional[NotificationOutbox]:
    """Queue the letter for the subscription's payer; the caller commits and may deliver it right away."""
    user = db.get(User, sub.user_id)
    if user is None or user.deleted_at is not None:
        return None
    email, language = _recipient(db, user)
    if not email:
        return None
    mode = "period_end" if sub.cancel_at_period_end else "now"
    cycle = sub.reactivated_at.isoformat() if sub.reactivated_at else "first"
    return enqueue_notification(db, event_key=f"subscription:{sub.id}:cancelled:{mode}:{cycle}"[:160], kind=KIND,
                                recipient=email, user_id=user.id, language=language,
                                payload={"name": user.full_name or "", "until": _until(db, user, sub)})


def render(row: NotificationOutbox) -> OutboundMessage:
    subject, intro, until_text, ended_text, sign = _TEXTS[row.language if row.language in _TEXTS else FALLBACK]
    payload = row.payload or {}
    until = payload.get("until")
    body = (intro.format(name=payload.get("name") or "")
            + (until_text.format(until=until) if until else ended_text) + sign)
    return OutboundMessage(channel="email", recipient=row.recipient, subject=subject, text=body)
