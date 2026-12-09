"""Queue and render password reset emails.

The outbox row stores only the user id. The reset token is issued when the message is
actually rendered, so the raw token lives in the email link and not in the database, and
the link is built from the configured FRONTEND_URL rather than any request header.
"""
import secrets
from html import escape
from urllib.parse import quote, urlsplit

from sqlalchemy.orm import Session

from app.api.core.config import settings
from app.api.core.logger import get_logger
from app.api.core.notification_outbox import enqueue_notification
from app.api.core.notification_transport import OutboundMessage
from app.api.crud import crud_password_reset
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.user import User

KIND = "password_reset"
FALLBACK = "en"
logger = get_logger("password_reset_email")

_TEXTS = {
    "en": (
        "Reset your Xtrix password",
        "Hello {name},\n\nwe received a request to reset your password. "
        "The link is valid for 30 minutes and can be used once:\n\n{link}\n\n"
        "If you did not ask for this, ignore this email; your password stays the same.\n\n{sign}",
        "The Xtrix team",
    ),
    "ru": (
        "Сброс пароля Xtrix",
        "Здравствуйте, {name}!\n\nМы получили запрос на сброс пароля. "
        "Ссылка действует 30 минут и может быть использована один раз:\n\n{link}\n\n"
        "Если вы не запрашивали сброс, просто проигнорируйте письмо; пароль останется прежним.\n\n{sign}",
        "Команда Xtrix",
    ),
    "cs": (
        "Obnovení hesla Xtrix",
        "Dobrý den, {name},\n\nobdrželi jsme žádost o obnovení hesla. "
        "Odkaz je platný 30 minut a lze jej použít pouze jednou:\n\n{link}\n\n"
        "Pokud jste o obnovení nežádali, tento e-mail ignorujte; heslo zůstane stejné.\n\n{sign}",
        "Tým Xtrix",
    ),
    "pl": (
        "Reset hasła Xtrix",
        "Dzień dobry, {name},\n\notrzymaliśmy prośbę o zresetowanie hasła. "
        "Link jest ważny przez 30 minut i można go użyć tylko raz:\n\n{link}\n\n"
        "Jeśli to nie Państwo wysłali tę prośbę, prosimy zignorować tę wiadomość; hasło pozostanie bez zmian.\n\n{sign}",
        "Zespół Xtrix",
    ),
    "de": (
        "Passwort für Xtrix zurücksetzen",
        "Guten Tag {name},\n\nwir haben eine Anfrage zum Zurücksetzen Ihres Passworts erhalten. "
        "Der Link ist 30 Minuten gültig und kann nur einmal verwendet werden:\n\n{link}\n\n"
        "Falls Sie dies nicht angefordert haben, ignorieren Sie diese E-Mail; Ihr Passwort bleibt unverändert.\n\n{sign}",
        "Das Xtrix-Team",
    ),
}


# Same link and token as a reset, but for accounts made through Google that never had a password
_SETUP_TEXTS = {
    "en": (
        "Set a password for Xtrix",
        "Hello {name},\n\nyou asked to add a password to your Xtrix account. "
        "After that you can sign in with your email and password as well as with Google. "
        "The link is valid for 30 minutes and can be used once:\n\n{link}\n\n"
        "If you did not ask for this, ignore this email; nothing changes.\n\n{sign}",
        "The Xtrix team",
    ),
    "ru": (
        "Пароль для Xtrix",
        "Здравствуйте, {name}!\n\nВы попросили добавить пароль к аккаунту Xtrix. "
        "После этого входить можно будет и по email с паролем, и через Google. "
        "Ссылка действует 30 минут и может быть использована один раз:\n\n{link}\n\n"
        "Если вы этого не запрашивали, просто проигнорируйте письмо; ничего не изменится.\n\n{sign}",
        "Команда Xtrix",
    ),
    "cs": (
        "Nastavení hesla pro Xtrix",
        "Dobrý den, {name},\n\npožádali jste o přidání hesla k účtu Xtrix. "
        "Poté se budete moci přihlásit e-mailem a heslem i přes Google. "
        "Odkaz je platný 30 minut a lze jej použít pouze jednou:\n\n{link}\n\n"
        "Pokud jste o to nežádali, tento e-mail ignorujte; nic se nezmění.\n\n{sign}",
        "Tým Xtrix",
    ),
    "pl": (
        "Ustaw hasło do Xtrix",
        "Dzień dobry, {name},\n\nprzyjęliśmy prośbę o dodanie hasła do konta Xtrix. "
        "Dzięki temu będzie można logować się adresem e-mail i hasłem, a także przez Google. "
        "Link jest ważny przez 30 minut i można go użyć tylko raz:\n\n{link}\n\n"
        "Jeśli to nie Państwo wysłali tę prośbę, prosimy zignorować tę wiadomość; nic się nie zmieni.\n\n{sign}",
        "Zespół Xtrix",
    ),
    "de": (
        "Passwort für Xtrix festlegen",
        "Guten Tag {name},\n\nSie haben darum gebeten, Ihrem Xtrix-Konto ein Passwort hinzuzufügen. "
        "Danach können Sie sich mit E-Mail-Adresse und Passwort sowie mit Google anmelden. "
        "Der Link ist 30 Minuten gültig und kann nur einmal verwendet werden:\n\n{link}\n\n"
        "Falls Sie dies nicht angefordert haben, ignorieren Sie diese E-Mail; es ändert sich nichts.\n\n{sign}",
        "Das Xtrix-Team",
    ),
}
PURPOSE_SETUP = "setup"


class PasswordResetEmailError(Exception):
    pass


def _frontend_base() -> str:
    base = (settings.frontend_url or "").strip().rstrip("/")
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise PasswordResetEmailError("frontend_url is not configured")
    return base


def _html(body: str, link: str) -> str:
    anchor = f'<a href="{escape(link, quote=True)}">{escape(link)}</a>'
    paragraphs = []
    for paragraph in body.split("\n\n"):
        escaped = escape(paragraph)
        if link:
            escaped = escaped.replace(escape(link), anchor)
        paragraphs.append(f"<p>{escaped}</p>")
    return "<html><body>" + "".join(paragraphs) + "</body></html>"


def queue_password_reset(
    db: Session, user: User, language: str | None = None, *, setup: bool = False,
) -> NotificationOutbox:
    event_key = f"user:{user.id}:password_reset:{secrets.token_hex(12)}"
    return enqueue_notification(
        db,
        event_key=event_key,
        kind=KIND,
        recipient=user.email,
        user_id=user.id,
        language=language if language in _TEXTS else None,
        payload={"purpose": PURPOSE_SETUP} if setup else None,
    )


def render_password_reset(db: Session, row: NotificationOutbox) -> OutboundMessage:
    user = db.get(User, row.user_id) if row.user_id else None
    if user is None or user.deleted_at is not None:
        raise PasswordResetEmailError("reset user not found")
    base = _frontend_base()
    raw_token = crud_password_reset.issue_token(db, user.id)[1]
    link = f"{base}/reset-password#token={quote(raw_token, safe='')}"
    language = row.language if row.language in _TEXTS else FALLBACK
    texts = _SETUP_TEXTS if (row.payload or {}).get("purpose") == PURPOSE_SETUP else _TEXTS
    subject, body, sign = texts[language]
    values = {"name": user.full_name or "", "link": link, "sign": sign}
    subject = subject.format(**values)
    body = body.format(**values)
    logger.info(f"Password reset email prepared for user_id={user.id}")
    return OutboundMessage(
        channel="email",
        recipient=row.recipient,
        subject=subject,
        text=body,
        html=_html(body, link),
    )
