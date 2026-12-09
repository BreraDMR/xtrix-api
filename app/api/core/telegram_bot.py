"""The Xtrix service bot: one bot for the platform, for staff (not a salon's bot for its clients).

A chat is trusted only after it sent a one-time /start token made in Xtrix by a signed-in account.
Nothing here talks to Telegram: answers and alerts are outbox rows on the ``telegram`` channel,
the worker sends them, so a webhook never waits on the network inside a transaction.
"""
import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.i18n import language_code
from app.api.core.notification_outbox import enqueue_notification
from app.api.core.notification_transport import OutboundMessage
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.telegram_link import TelegramLink, TelegramLinkToken, TelegramLoginCode, TelegramUpdate
from app.db.models.user import User

CHANNEL = "telegram"
KIND = "telegram_service"
LINK_TTL = timedelta(minutes=15)
CODE_KIND = "telegram_login_code"
CODE_PURPOSES = ("login", "setup")
CODE_TTL = timedelta(minutes=5)
CODE_ATTEMPTS = 5
CODE_RESEND_AFTER = timedelta(seconds=60)

_TEXTS = {
    "linked": {
        "en": "Done: this chat is linked to your Xtrix account. Service messages will come here.",
        "ru": "Готово: этот чат привязан к вашему аккаунту Xtrix. Служебные сообщения будут приходить сюда.",
        "cs": "Hotovo: tento chat je propojen s vaším účtem Xtrix. Servisní zprávy budou chodit sem.",
        "pl": "Gotowe: ten czat jest połączony z kontem Xtrix. Wiadomości serwisowe będą przychodzić tutaj.",
        "de": "Erledigt: Dieser Chat ist mit Ihrem Xtrix-Konto verknüpft. Servicenachrichten kommen künftig hierher.",
    },
    "bad_link": {
        "en": "This link has expired or was already used. Get a new one in Xtrix: Settings, Telegram.",
        "ru": "Ссылка устарела или уже использована. Возьмите новую в Xtrix: Настройки, Telegram.",
        "cs": "Odkaz vypršel nebo už byl použit. Nový získáte v Xtrix: Nastavení, Telegram.",
        "pl": "Link wygasł lub został już użyty. Nowy znajdziesz w Xtrix: Ustawienia, Telegram.",
        "de": "Der Link ist abgelaufen oder wurde bereits verwendet. Einen neuen erhalten Sie in Xtrix unter Einstellungen, Telegram.",
    },
    "stranger": {
        "en": "This is the Xtrix service bot. Link this chat in Xtrix: Settings, Telegram. "
              "No account yet and you work at a salon on Xtrix? Send /join.",
        "ru": "Это служебный бот Xtrix. Привяжите этот чат в Xtrix: Настройки, Telegram. "
              "Аккаунта ещё нет, а вы работаете в салоне на Xtrix? Отправьте /join.",
        "cs": "Toto je servisní bot Xtrix. Propojte tento chat v Xtrix: Nastavení, Telegram. "
              "Ještě nemáte účet a pracujete v salonu na Xtrix? Pošlete /join.",
        "pl": "To jest bot serwisowy Xtrix. Połącz ten czat w Xtrix: Ustawienia, Telegram. Nie masz jeszcze konta, a pracujesz w salonie w Xtrix? Wyślij /join.",
        "de": "Dies ist der Service-Bot von Xtrix. Verknüpfen Sie diesen Chat in Xtrix unter Einstellungen, Telegram. Sie haben noch kein Konto und arbeiten in einem Salon bei Xtrix? Senden Sie /join.",
    },
    "busy": {
        "en": "Login codes of another Xtrix account come to this chat, so it can't be linked again.",
        "ru": "В этот чат приходят коды входа другого аккаунта Xtrix, привязать его заново нельзя.",
        "cs": "Do tohoto chatu chodí přihlašovací kódy jiného účtu Xtrix, znovu ho propojit nelze.",
        "pl": "Do tego czatu przychodzą kody logowania innego konta Xtrix, więc nie można go połączyć ponownie.",
        "de": "In diesen Chat kommen die Anmeldecodes eines anderen Xtrix-Kontos, daher kann er nicht erneut verknüpft werden.",
    },
    "code_login": {
        "en": "Xtrix login code: {code}. It works for 5 minutes. If you are not logging in, change your password.",
        "ru": "Код входа в Xtrix: {code}. Действует 5 минут. Если вы не входите — смените пароль.",
        "cs": "Přihlašovací kód Xtrix: {code}. Platí 5 minut. Pokud se nepřihlašujete, změňte si heslo.",
        "pl": "Kod logowania do Xtrix: {code}. Jest ważny przez 5 minut. Jeśli to nie Ty się logujesz, zmień hasło.",
        "de": "Xtrix-Anmeldecode: {code}. Er ist 5 Minuten gültig. Falls Sie sich nicht anmelden, ändern Sie Ihr Passwort.",
    },
    "code_setup": {
        "en": "Code to change login codes in Xtrix settings: {code}. It works for 5 minutes.",
        "ru": "Код для настройки кодов входа в Xtrix: {code}. Действует 5 минут.",
        "cs": "Kód pro nastavení přihlašovacích kódů v Xtrix: {code}. Platí 5 minut.",
        "pl": "Kod do zmiany ustawień kodów logowania w Xtrix: {code}. Jest ważny przez 5 minut.",
        "de": "Code zum Ändern der Anmeldecodes in den Xtrix-Einstellungen: {code}. Er ist 5 Minuten gültig.",
    },
    "known": {
        "en": "This chat is linked to Xtrix. Service messages will come here.",
        "ru": "Этот чат привязан к Xtrix. Служебные сообщения будут приходить сюда.",
        "cs": "Tento chat je propojen s Xtrix. Servisní zprávy budou chodit sem.",
        "pl": "Ten czat jest połączony z Xtrix. Wiadomości serwisowe będą przychodzić tutaj.",
        "de": "Dieser Chat ist mit Xtrix verknüpft. Servicenachrichten kommen künftig hierher.",
    },
}


def _language(code: Any) -> str:
    code = str(code or "").lower()[:2]
    if code == "ru":
        return "ru"
    if code in ("cs", "sk"):
        return "cs"
    if code == "pl":
        return "pl"
    if code == "de":
        return "de"
    return "en"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def bot_username() -> Optional[str]:
    return settings.telegram_bot_username.strip().lstrip("@") or None


def webhook_secret() -> str:
    return settings.telegram_webhook_secret.get_secret_value()


def make_link(db: Session, user: User) -> tuple[str, Any]:
    """A t.me link that links the chat it is opened in to this account. The caller commits."""
    token = secrets.token_urlsafe(24)  # Telegram allows 64 chars of A-Z a-z 0-9 _ - in /start
    expires_at = utcnow() + LINK_TTL
    db.add(TelegramLinkToken(user_id=user.id, token_hash=_hash(token), expires_at=expires_at))
    return f"https://t.me/{bot_username()}?start={token}", expires_at


def queue_message(db: Session, chat_id: int, text: str, *, key: str, user_id: Optional[int] = None,
                  language: Optional[str] = None) -> None:
    enqueue_notification(db, event_key=f"tg:{key}"[:160], kind=KIND, channel=CHANNEL, recipient=str(chat_id),
                         user_id=user_id, language=language, payload={"text": text})


def queue_platform_alert(db: Session, text: str, *, key: str) -> int:
    """The same alert to every platform admin with a linked chat, once per key. The caller commits."""
    links = (db.query(TelegramLink).join(User, User.id == TelegramLink.user_id)
             .filter(User.role == "admin", User.deleted_at.is_(None)).all())
    for link in links:
        queue_message(db, link.chat_id, text, key=f"alert:{key}:{link.user_id}", user_id=link.user_id)
    return len(links)


def _first_time(db: Session, update_id: int) -> bool:
    inserted = db.execute(pg_insert(TelegramUpdate).values(update_id=update_id, received_at=utcnow())
                          .on_conflict_do_nothing(index_elements=[TelegramUpdate.update_id])
                          .returning(TelegramUpdate.update_id)).first()
    return inserted is not None


def handle_update(db: Session, update: Any) -> Optional[dict]:
    """Act on one webhook update; anything we don't understand is ignored. The caller commits.

    Returns a Bot API call for the webhook answer, if any (Telegram runs it, so no network call here).
    """
    if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
        return None
    if isinstance(update.get("callback_query"), dict):
        if not _first_time(db, update["update_id"]):
            return None
        from app.api.core import telegram_join  # it builds on this module
        return telegram_join.on_button(db, update["callback_query"])
    message = update.get("message")
    if not isinstance(message, dict):
        return None
    chat = message.get("chat")
    sender = message.get("from") if isinstance(message.get("from"), dict) else {}
    if not isinstance(chat, dict) or chat.get("type") != "private" or not isinstance(chat.get("id"), int):
        # groups and channels never get anything from this bot
        return None
    if not _first_time(db, update["update_id"]):
        return None
    chat_id = chat["id"]
    language = _language(sender.get("language_code"))
    text = message.get("text") if isinstance(message.get("text"), str) else ""
    key = f"update:{update['update_id']}"

    command, _, argument = text.strip().partition(" ")
    if command == "/start" and argument.strip():
        user = _use_token(db, argument.strip())
        if user is None:
            queue_message(db, chat_id, _TEXTS["bad_link"][language], key=key, language=language)
            return None
        if not _link(db, user, chat_id, sender.get("username"), language):
            queue_message(db, chat_id, _TEXTS["busy"][language], key=key, language=language)
            return None
        queue_message(db, chat_id, _TEXTS["linked"][language], key=key, user_id=user.id, language=language)
        return None
    link = db.query(TelegramLink).filter(TelegramLink.chat_id == chat_id).first()
    if link is None:
        from app.api.core import telegram_join
        if telegram_join.on_stranger_message(db, chat_id, sender, language, text, key):
            return None
    reply = "known" if link is not None else "stranger"
    queue_message(db, chat_id, _TEXTS[reply][language], key=key, user_id=link.user_id if link else None,
                  language=language)
    return None


def _use_token(db: Session, token: str) -> Optional[User]:
    if len(token) > 64:
        return None
    row = (db.query(TelegramLinkToken).filter(TelegramLinkToken.token_hash == _hash(token))
           .with_for_update().first())
    now = utcnow()
    if row is None or row.used_at is not None or row.expires_at <= now:
        return None
    row.used_at = now
    user = db.get(User, row.user_id)
    if user is None or user.deleted_at is not None:
        return None
    return user


def _link(db: Session, user: User, chat_id: int, username: Any, language: str) -> bool:
    taken = db.query(TelegramLink).filter(TelegramLink.chat_id == chat_id).with_for_update().first()
    if taken is not None and taken.user_id != user.id and taken.login_codes:
        # this chat is someone's second factor: a fresh link must never quietly take it away
        return False
    # one chat per account and one account per chat: the newest link wins on both sides
    db.query(TelegramLink).filter((TelegramLink.user_id == user.id) | (TelegramLink.chat_id == chat_id)).delete(
        synchronize_session=False)
    db.flush()
    db.add(TelegramLink(user_id=user.id, chat_id=chat_id, language=language,
                        username=username[:64] if isinstance(username, str) else None))
    return True


# --- second factor (N2): one-time codes in the linked chat ---------------------------------------

def _code_hash(user_id: int, purpose: str, code: str) -> str:
    # keyed, so six digits can't be looked up from a copy of the table alone
    key = settings.jwt_secret.encode()
    return hmac.new(key, f"{user_id}:{purpose}:{code}".encode(), hashlib.sha256).hexdigest()


def link_of(db: Session, user_id: int, *, for_update: bool = False) -> Optional[TelegramLink]:
    query = db.query(TelegramLink).filter(TelegramLink.user_id == user_id)
    if for_update:
        query = query.with_for_update()
    return query.first()


def queue_code(db: Session, link: TelegramLink, purpose: str) -> Optional[str]:
    """Queue a code message to the linked chat; None when one went out less than a minute ago.

    The code itself is made when the message is rendered (render_code). The caller commits.
    """
    assert purpose in CODE_PURPOSES
    if _recent_purpose(db, link.user_id, purpose, utcnow() - CODE_RESEND_AFTER):
        return None
    key = f"tg:code:{purpose}:{link.user_id}:{secrets.token_hex(8)}"
    enqueue_notification(db, event_key=key, kind=CODE_KIND, channel=CHANNEL, recipient=str(link.chat_id),
                         user_id=link.user_id, language=link.language, payload={"purpose": purpose})
    return key


def _recent_purpose(db: Session, user_id: int, purpose: str, since) -> bool:
    rows = (db.query(NotificationOutbox.payload)
            .filter(NotificationOutbox.kind == CODE_KIND, NotificationOutbox.user_id == user_id,
                    NotificationOutbox.created_at > since).all())
    return any((payload or {}).get("purpose") == purpose for (payload,) in rows)


def render_code(db: Session, row: NotificationOutbox) -> OutboundMessage:
    """Make the code now and put it into the message; older unused codes of the same purpose die."""
    purpose = (row.payload or {}).get("purpose")
    if purpose not in CODE_PURPOSES or row.user_id is None:
        raise ValueError("login code message without a purpose or account")
    now = utcnow()
    (db.query(TelegramLoginCode)
     .filter(TelegramLoginCode.user_id == row.user_id, TelegramLoginCode.purpose == purpose,
             TelegramLoginCode.used_at.is_(None), TelegramLoginCode.expires_at > now)
     .update({TelegramLoginCode.expires_at: now}, synchronize_session=False))
    code = f"{secrets.randbelow(10**6):06d}"
    db.add(TelegramLoginCode(user_id=row.user_id, purpose=purpose, code_hash=_code_hash(row.user_id, purpose, code),
                             expires_at=now + CODE_TTL))
    language = language_code(row.language)
    text = _TEXTS[f"code_{purpose}"][language].format(code=code)
    return OutboundMessage(channel=CHANNEL, recipient=row.recipient, text=text)


def check_code(db: Session, user_id: int, purpose: str, code: Optional[str]) -> bool:
    """True once for the newest live code of this purpose; five wrong tries burn it. The caller commits."""
    now = utcnow()
    row = (db.query(TelegramLoginCode)
           .filter(TelegramLoginCode.user_id == user_id, TelegramLoginCode.purpose == purpose,
                   TelegramLoginCode.used_at.is_(None), TelegramLoginCode.expires_at > now)
           .order_by(TelegramLoginCode.id.desc()).with_for_update().first())
    if row is None or row.attempts >= CODE_ATTEMPTS:
        return False
    if not code or not hmac.compare_digest(row.code_hash, _code_hash(user_id, purpose, code.strip())):
        row.attempts += 1
        return False
    row.used_at = now
    return True
