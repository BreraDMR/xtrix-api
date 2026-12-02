"""The Xtrix service bot: one bot for the platform, for staff (not a salon's bot for its clients).

A chat is trusted only after it sent a one-time /start token made in Xtrix by a signed-in account.
Nothing here talks to Telegram: answers and alerts are outbox rows on the ``telegram`` channel,
the worker sends them, so a webhook never waits on the network inside a transaction.
"""
import hashlib
import secrets
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.notification_outbox import enqueue_notification
from app.db.models.telegram_link import TelegramLink, TelegramLinkToken, TelegramUpdate
from app.db.models.user import User

CHANNEL = "telegram"
KIND = "telegram_service"
LINK_TTL = timedelta(minutes=15)

_TEXTS = {
    "linked": {
        "en": "Done: this chat is linked to your Xtrix account. Service messages will come here.",
        "ru": "Готово: этот чат привязан к вашему аккаунту Xtrix. Служебные сообщения будут приходить сюда.",
        "cs": "Hotovo: tento chat je propojen s vaším účtem Xtrix. Servisní zprávy budou chodit sem.",
    },
    "bad_link": {
        "en": "This link has expired or was already used. Get a new one in Xtrix: Settings, Telegram.",
        "ru": "Ссылка устарела или уже использована. Возьмите новую в Xtrix: Настройки, Telegram.",
        "cs": "Odkaz vypršel nebo už byl použit. Nový získáte v Xtrix: Nastavení, Telegram.",
    },
    "stranger": {
        "en": "This is the Xtrix service bot. Link this chat in Xtrix: Settings, Telegram.",
        "ru": "Это служебный бот Xtrix. Привяжите этот чат в Xtrix: Настройки, Telegram.",
        "cs": "Toto je servisní bot Xtrix. Propojte tento chat v Xtrix: Nastavení, Telegram.",
    },
    "known": {
        "en": "This chat is linked to Xtrix. Service messages will come here.",
        "ru": "Этот чат привязан к Xtrix. Служебные сообщения будут приходить сюда.",
        "cs": "Tento chat je propojen s Xtrix. Servisní zprávy budou chodit sem.",
    },
}


def _language(code: Any) -> str:
    code = str(code or "").lower()[:2]
    if code == "ru":
        return "ru"
    if code in ("cs", "sk"):
        return "cs"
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


def handle_update(db: Session, update: Any) -> None:
    """Act on one webhook update; anything we don't understand is ignored. The caller commits."""
    if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
        return
    message = update.get("message")
    if not isinstance(message, dict):
        return
    chat = message.get("chat")
    sender = message.get("from") if isinstance(message.get("from"), dict) else {}
    if not isinstance(chat, dict) or chat.get("type") != "private" or not isinstance(chat.get("id"), int):
        # groups and channels never get anything from this bot
        return
    if not _first_time(db, update["update_id"]):
        return
    chat_id = chat["id"]
    language = _language(sender.get("language_code"))
    text = message.get("text") if isinstance(message.get("text"), str) else ""
    key = f"update:{update['update_id']}"

    command, _, argument = text.strip().partition(" ")
    if command == "/start" and argument.strip():
        user = _use_token(db, argument.strip())
        if user is None:
            queue_message(db, chat_id, _TEXTS["bad_link"][language], key=key, language=language)
            return
        _link(db, user, chat_id, sender.get("username"), language)
        queue_message(db, chat_id, _TEXTS["linked"][language], key=key, user_id=user.id, language=language)
        return
    link = db.query(TelegramLink).filter(TelegramLink.chat_id == chat_id).first()
    reply = "known" if link is not None else "stranger"
    queue_message(db, chat_id, _TEXTS[reply][language], key=key, user_id=link.user_id if link else None,
                  language=language)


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


def _link(db: Session, user: User, chat_id: int, username: Any, language: str) -> None:
    # one chat per account and one account per chat: the newest link wins on both sides
    db.query(TelegramLink).filter((TelegramLink.user_id == user.id) | (TelegramLink.chat_id == chat_id)).delete(
        synchronize_session=False)
    db.flush()
    db.add(TelegramLink(user_id=user.id, chat_id=chat_id, language=language,
                        username=username[:64] if isinstance(username, str) else None))
