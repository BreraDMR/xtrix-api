"""A salon's own Telegram bot (C2): checking it, its webhook and clients' /start links.

The bot token lives in the salon's channel account (encrypted). The owner's test asks Telegram
who the bot is and registers our webhook with a fresh secret; only the secret's hash is kept.
A client gets a one-time /start link from the booking page, and the chat is tied to that
salon's client card. Replies go back in the webhook answer, so handling an update calls no one.
"""
from datetime import timedelta
import hashlib
import hmac
import logging
import secrets
from typing import Any, Optional

import requests
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.api.core import channel_accounts
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.notification_transport import TELEGRAM_API_URL, DeliveryResult
from app.db.models.business import Business
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.client import Client
from app.db.models.client_telegram_link import ClientTelegramLink, ClientTelegramLinkToken, SalonTelegramUpdate

logger = logging.getLogger(__name__)

PROVIDER = "salon_telegram"
LINK_TTL = timedelta(days=7)

_TEXTS = {
    "linked": {
        "en": "Done: {salon} will send your booking messages here.",
        "ru": "Готово: {salon} будет присылать сюда сообщения о ваших записях.",
        "cs": "Hotovo: {salon} vám sem bude posílat zprávy o rezervacích.",
        "pl": "Gotowe: {salon} będzie tu wysyłać wiadomości o rezerwacjach.",
        "de": "Erledigt: {salon} sendet Ihnen Nachrichten zu Ihren Buchungen künftig hierher.",
    },
    "confirmed": {
        "en": "Thank you, your visit is confirmed.",
        "ru": "Спасибо, визит подтверждён.",
        "cs": "Děkujeme, návštěva je potvrzena.",
        "pl": "Dziękujemy, wizyta została potwierdzona.",
        "de": "Vielen Dank, Ihr Besuch ist bestätigt.",
    },
    "cannot_confirm": {
        "en": "This visit can't be confirmed any more.",
        "ru": "Этот визит уже нельзя подтвердить.",
        "cs": "Tuto návštěvu už nelze potvrdit.",
        "pl": "Tej wizyty nie można już potwierdzić.",
        "de": "Dieser Besuch kann nicht mehr bestätigt werden.",
    },
    "bad_link": {
        "en": "This link no longer works. Open the bot again from your booking page.",
        "ru": "Эта ссылка больше не работает. Откройте бота заново со страницы записи.",
        "cs": "Tento odkaz už nefunguje. Otevřete bota znovu ze stránky rezervace.",
        "pl": "Ten link już nie działa. Otwórz bota ponownie ze strony rezerwacji.",
        "de": "Dieser Link funktioniert nicht mehr. Öffnen Sie den Bot erneut über die Buchungsseite.",
    },
}


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _language(code: Any) -> str:
    code = str(code or "").lower()
    if code.startswith("ru"):
        return "ru"
    if code.startswith(("cs", "sk")):
        return "cs"
    if code.startswith("pl"):
        return "pl"
    if code.startswith("de"):
        return "de"
    return "en"


def _call(token: str, method: str, payload: Optional[dict] = None) -> Optional[dict]:
    # the token is part of the URL: never log the URL or the exception text
    try:
        resp = requests.post(f"{TELEGRAM_API_URL}/bot{token}/{method}", json=payload or {}, timeout=10)
        body = resp.json()
    except Exception as exc:
        logger.warning("Salon bot %s failed: %s", method, type(exc).__name__)
        return None
    if resp.status_code != 200 or not isinstance(body, dict) or not body.get("ok"):
        logger.warning("Salon bot %s answered %s", method, resp.status_code)
        return None
    return body


def webhook_url(account_id: int) -> str:
    return f"{settings.public_api_url.rstrip('/')}/public/telegram/salons/{account_id}/webhook"


def verify(row: BusinessChannelAccount) -> DeliveryResult:
    """getMe must be the bot the owner named, then the webhook goes to us with a new secret."""
    if not settings.public_api_url.strip():
        return DeliveryResult("skipped", PROVIDER, error="public_api_url_not_set")
    try:
        token = channel_accounts.credentials_of(row)["bot_token"]
    except channel_accounts.ChannelKeysUnavailable:
        return DeliveryResult("failed", PROVIDER, error="channel_keys_unavailable")
    me = _call(token, "getMe")
    if me is None:
        return DeliveryResult("failed", PROVIDER, error="telegram_getme_failed")
    username = str((me.get("result") or {}).get("username") or "")
    if username.casefold() != row.sender.lstrip("@").casefold():
        return DeliveryResult("failed", PROVIDER, error="telegram_bot_mismatch")
    secret = secrets.token_urlsafe(32)
    hooked = _call(token, "setWebhook", {"url": webhook_url(row.id), "secret_token": secret,
                                          "allowed_updates": ["message", "callback_query", "business_connection",
                                                              "business_message"],
                                          "drop_pending_updates": True})
    if hooked is None:
        return DeliveryResult("failed", PROVIDER, error="telegram_webhook_failed")
    row.webhook_secret_hash = _hash(secret)
    return DeliveryResult("sent", PROVIDER)


def working_bot(db: Session, business_id: int) -> Optional[BusinessChannelAccount]:
    return db.execute(select(BusinessChannelAccount).where(
        BusinessChannelAccount.business_id == business_id, BusinessChannelAccount.channel == "telegram",
        BusinessChannelAccount.status == "verified", BusinessChannelAccount.webhook_secret_hash.is_not(None),
    )).scalar_one_or_none()


def start_link(db: Session, business_id: int, client_id: int) -> Optional[str]:
    """A one-time t.me link that ties the opener's chat to this client; None without a working bot."""
    bot = working_bot(db, business_id)
    if bot is None:
        return None
    token = secrets.token_urlsafe(24)  # 32 characters of A-Z a-z 0-9 _ -, Telegram allows 64
    db.add(ClientTelegramLinkToken(business_id=business_id, client_id=client_id, token_hash=_hash(token),
                                   expires_at=utcnow() + LINK_TTL))
    db.flush()
    return f"https://t.me/{bot.sender.lstrip('@')}?start={token}"


def chat_of(db: Session, business_id: int, client_id: int) -> Optional[int]:
    return db.execute(select(ClientTelegramLink.chat_id).where(
        ClientTelegramLink.business_id == business_id, ClientTelegramLink.client_id == client_id,
    )).scalar_one_or_none()


def client_of_chat(db: Session, business_id: int, chat_id: int) -> Optional[int]:
    return db.execute(select(ClientTelegramLink.client_id).where(
        ClientTelegramLink.business_id == business_id, ClientTelegramLink.chat_id == chat_id,
    )).scalar_one_or_none()


def _to_inbox(db: Session, business_id: int, chat_id: int, text: str, sender: dict) -> None:
    from app.api.core import inbox

    name = " ".join(str(sender.get(key) or "").strip() for key in ("first_name", "last_name")).strip()
    title = name or (f"@{sender['username']}" if isinstance(sender.get("username"), str) else "")
    inbox.record_inbound(db, business_id, "telegram", str(chat_id), text, title=title,
                         client_id=client_of_chat(db, business_id, chat_id))


def secret_matches(row: BusinessChannelAccount, given: str) -> bool:
    return bool(row.webhook_secret_hash) and hmac.compare_digest(_hash(given), row.webhook_secret_hash)


def _first_time(db: Session, account_id: int, update_id: int) -> bool:
    inserted = db.execute(pg_insert(SalonTelegramUpdate).values(
        channel_account_id=account_id, update_id=update_id, received_at=utcnow(),
    ).on_conflict_do_nothing().returning(SalonTelegramUpdate.update_id)).first()
    return inserted is not None


def _reply(chat_id: int, text: str) -> dict:
    # run by Telegram itself as the answer to the webhook call
    return {"method": "sendMessage", "chat_id": chat_id, "text": text}


def handle_update(db: Session, account: BusinessChannelAccount, update: Any) -> Optional[dict]:
    """Act on one update of the salon's bot; the caller commits. Anything else is ignored for now."""
    if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
        return None
    if isinstance(update.get("callback_query"), dict):
        if not _first_time(db, account.id, update["update_id"]):
            return None
        return _on_button(db, account, update["callback_query"])
    for kind, act in (("business_connection", _on_connection), ("business_message", _on_business_message)):
        if isinstance(update.get(kind), dict):
            if _first_time(db, account.id, update["update_id"]):
                act(db, account, update[kind])
            return None
    message = update.get("message")
    if not isinstance(message, dict):
        return None
    chat = message.get("chat")
    sender = message.get("from") if isinstance(message.get("from"), dict) else {}
    if not isinstance(chat, dict) or chat.get("type") != "private" or not isinstance(chat.get("id"), int):
        return None
    if not _first_time(db, account.id, update["update_id"]):
        return None
    text = message.get("text") if isinstance(message.get("text"), str) else ""
    command, _, argument = text.strip().partition(" ")
    if not text.strip().startswith("/"):
        if text.strip():
            _to_inbox(db, account.business_id, chat["id"], text.strip(), sender)
        return None
    if command != "/start" or not argument.strip():
        return None
    language = _language(sender.get("language_code"))
    client = _use_token(db, account.business_id, argument.strip())
    if client is None:
        return _reply(chat["id"], _TEXTS["bad_link"][language])
    link_chat(db, account.business_id, client.id, chat["id"], sender.get("username"), language)
    business = db.get(Business, account.business_id)
    return _reply(chat["id"], _TEXTS["linked"][language].format(salon=business.name if business else ""))


def _use_token(db: Session, business_id: int, token: str) -> Optional[Client]:
    if len(token) > 64:
        return None
    row = db.execute(select(ClientTelegramLinkToken).where(
        ClientTelegramLinkToken.token_hash == _hash(token),
        # a link made by another salon never opens in this salon's bot
        ClientTelegramLinkToken.business_id == business_id,
    ).with_for_update()).scalar_one_or_none()
    now = utcnow()
    if row is None or row.used_at is not None or row.expires_at <= now:
        return None
    row.used_at = now
    client = db.get(Client, row.client_id)
    if client is None or getattr(client, "deleted_at", None) is not None:
        return None
    return client


def link_chat(db: Session, business_id: int, client_id: int, chat_id: int, username: Any = None,
              language: Optional[str] = None) -> None:
    # one chat per client and one client per chat in a salon: the newest link wins on both sides
    db.query(ClientTelegramLink).filter(
        ClientTelegramLink.business_id == business_id,
        (ClientTelegramLink.client_id == client_id) | (ClientTelegramLink.chat_id == chat_id),
    ).delete(synchronize_session=False)
    db.flush()
    db.add(ClientTelegramLink(business_id=business_id, client_id=client_id, chat_id=chat_id, language=language,
                              username=username[:64] if isinstance(username, str) else None))


def _on_button(db: Session, account: BusinessChannelAccount, press: dict) -> Optional[dict]:
    """"Confirm" under a reminder: only the client's own linked chat, only their visit in this salon."""
    from app.api.core.booking_manage_policy import confirmation_block_reason
    from app.db.models.visit import Visit

    if not isinstance(press.get("id"), str):
        return None
    sender = press.get("from") if isinstance(press.get("from"), dict) else {}
    language = _language(sender.get("language_code"))
    answer = {"method": "answerCallbackQuery", "callback_query_id": press["id"]}
    action, _, raw_id = str(press.get("data") or "").partition(":")
    if action != "confirm" or not raw_id.isdigit() or not isinstance(sender.get("id"), int):
        return answer
    visit = db.execute(select(Visit).where(Visit.id == int(raw_id), Visit.business_id == account.business_id,
                                           Visit.deleted_at.is_(None)).with_for_update()).scalar_one_or_none()
    if visit is None or chat_of(db, account.business_id, visit.client_id) != sender["id"]:
        # someone else's visit, or a chat that isn't this client's: say nothing about it
        return {**answer, "text": _TEXTS["cannot_confirm"][language]}
    if confirmation_block_reason(visit) is not None:
        return {**answer, "text": _TEXTS["cannot_confirm"][language]}
    if visit.client_confirmed_at is None:
        visit.client_confirmed_at = utcnow()
    return {**answer, "text": _TEXTS["confirmed"][language]}


# C11: Telegram from the salon's own account through Telegram Business. The owner connects the salon's bot to
# their own account; anyone with Premium could connect it to theirs, so a new connection stays "pending" until
# the owner accepts it in Xtrix, and nothing it brings is kept before that. Kept in the account's options.
BUSINESS = "telegram_business"


def business_of(row: BusinessChannelAccount) -> Optional[dict]:
    business = (row.options or {}).get(BUSINESS)
    return business if isinstance(business, dict) else None


def _set_business(row: BusinessChannelAccount, business: Optional[dict]) -> None:
    options = {key: value for key, value in (row.options or {}).items() if key != BUSINESS}
    if business:
        options[BUSINESS] = business
    # a new dict, so the JSON column sees the change
    row.options = options or None


def _on_connection(db: Session, account: BusinessChannelAccount, connection: dict) -> None:
    user = connection.get("user") if isinstance(connection.get("user"), dict) else {}
    connection_id, user_id = connection.get("id"), user.get("id")
    if not isinstance(connection_id, str) or not isinstance(user_id, int):
        return
    current = business_of(account)
    if current and current.get("user_id") != user_id and current.get("status") == "active":
        # someone else connecting the salon's bot to their own account does not replace the owner's
        logger.warning("Telegram Business connection of another account ignored for channel account %s", account.id)
        return
    if not connection.get("is_enabled"):
        if current and current.get("user_id") == user_id:
            _set_business(account, None)
        return
    rights = connection.get("rights") if isinstance(connection.get("rights"), dict) else {}
    same = bool(current) and current.get("user_id") == user_id and current.get("connection_id") == connection_id
    _set_business(account, {
        "connection_id": connection_id, "user_id": user_id,
        "status": current["status"] if same else "pending",
        "name": " ".join(str(user.get(key) or "").strip() for key in ("first_name", "last_name")).strip()[:120],
        "username": str(user.get("username") or "")[:64] or None,
        "can_reply": bool(rights.get("can_reply", connection.get("can_reply", False))),
    })


def _on_business_message(db: Session, account: BusinessChannelAccount, message: dict) -> None:
    business = business_of(account)
    if not business or business.get("status") != "active":
        return
    if message.get("business_connection_id") != business.get("connection_id"):
        return
    chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
    sender = message.get("from") if isinstance(message.get("from"), dict) else {}
    text = message.get("text").strip() if isinstance(message.get("text"), str) else ""
    if chat.get("type") != "private" or not isinstance(chat.get("id"), int) or not text:
        return
    if sender.get("id") == business.get("user_id"):
        # the owner writing from the phone: already in their chat, not a client's message
        return
    from app.api.core import inbox

    name = " ".join(str(sender.get(key) or "").strip() for key in ("first_name", "last_name")).strip()
    title = name or (f"@{sender['username']}" if isinstance(sender.get("username"), str) else "")
    inbox.record_inbound(db, account.business_id, "tg_business", str(chat["id"]), text, title=title)


def accept_business(row: BusinessChannelAccount) -> bool:
    business = business_of(row)
    if not business or business.get("status") != "pending":
        return False
    _set_business(row, {**business, "status": "active"})
    return True


def forget_business(row: BusinessChannelAccount) -> None:
    _set_business(row, None)
