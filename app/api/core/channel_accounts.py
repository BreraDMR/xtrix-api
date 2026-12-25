"""Salons' own channel accounts (C1): which providers a salon may plug in and its encrypted keys.

The keys are one JSON object, AES-GCM encrypted with the first key of CHANNEL_ACCOUNT_KEYS and
bound to the salon, channel and provider, so a blob copied to another row does not open. Older
keys in the list still decrypt, which is how keys rotate. Without a key nothing is saved.
"""
from base64 import urlsafe_b64decode
from dataclasses import dataclass
from email.utils import formataddr
import json
import os
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.core.config import settings
from app.api.core.logger import logger
from app.api.core.notification_transport import (
    CHANNEL_CAPABILITIES, BulkGateConfig, BulkGateTransport, ChannelCapabilities, NotificationTransport, SmtpConfig,
    InstagramTransport, SmtpEmailTransport, TelegramBotTransport, TwilioConfig, TwilioTransport,
)
from app.db.models.business_channel_account import BusinessChannelAccount

_AAD_VERSION = b"xtrix.channel-account.v1"
MAX_SECRET_LENGTH = 2048

_EMAIL = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
_PHONE = re.compile(r"^\+[1-9]\d{6,14}$")
_BOT = re.compile(r"^@?[A-Za-z][A-Za-z0-9_]{3,31}$")
_INSTAGRAM_ID = re.compile(r"^[0-9]{5,20}$")
_TEXT_SENDER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ]{2,10}$")


class ChannelKeysUnavailable(RuntimeError):
    """No usable CHANNEL_ACCOUNT_KEYS, or the blob was made with a key we no longer have."""


@dataclass(frozen=True)
class Provider:
    channel: str
    provider: str
    # in the order a form should ask for them
    credential_fields: tuple[str, ...]

    @property
    def capabilities(self) -> ChannelCapabilities:
        return CHANNEL_CAPABILITIES[self.channel]


PROVIDERS: tuple[Provider, ...] = (
    Provider("email", "smtp", ("host", "port", "username", "password")),
    Provider("sms", "twilio", ("account_sid", "auth_token")),
    # decision 22.11: SMS go through BulkGate
    Provider("sms", "bulkgate", ("application_id", "application_token")),
    Provider("whatsapp", "twilio", ("account_sid", "auth_token")),
    Provider("telegram", "telegram_bot", ("bot_token",)),
    # decision 23.12 (C12): until Xtrix has its own Meta app (C0) the salon plugs in its own one
    Provider("instagram", "meta_instagram", ("access_token", "app_secret")),
)


def provider_for(channel: str, provider: str) -> Provider | None:
    return next((p for p in PROVIDERS if p.channel == channel and p.provider == provider), None)


def normalize_sender(channel: str, sender: str, provider: str | None = None) -> str | None:
    """The sender in one shape per channel, or None when it doesn't fit the channel."""
    sender = sender.strip()
    if channel == "sms" and provider == "bulkgate" and not sender.startswith("+"):
        # a registered text sender: 3 to 11 letters, digits or spaces, as operators take it
        return sender if _TEXT_SENDER.match(sender) else None
    if channel == "email":
        return sender.lower() if _EMAIL.match(sender) else None
    if channel in ("sms", "whatsapp"):
        return sender if _PHONE.match(sender) else None
    if channel == "telegram":
        return "@" + sender.lstrip("@") if _BOT.match(sender) else None
    if channel == "instagram":
        # the professional account's numeric id (user_id of /me), not the @name: names change
        return sender if _INSTAGRAM_ID.match(sender) else None
    return None


@dataclass(frozen=True)
class _Key:
    key_id: str
    secret: bytes


def _keyring() -> list[_Key]:
    raw = settings.channel_account_keys.get_secret_value().strip()
    keys = []
    for part in filter(None, (piece.strip() for piece in raw.split(","))):
        key_id, sep, encoded = part.partition(":")
        try:
            secret = urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)) if sep else b""
        except ValueError:
            secret = b""
        if not key_id or len(key_id) > 32 or len(secret) != 32:
            raise ChannelKeysUnavailable("CHANNEL_ACCOUNT_KEYS is malformed")
        keys.append(_Key(key_id, secret))
    if not keys:
        raise ChannelKeysUnavailable("CHANNEL_ACCOUNT_KEYS is empty")
    return keys


def keys_available() -> bool:
    try:
        _keyring()
    except ChannelKeysUnavailable:
        return False
    return True


def _aesgcm(secret):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(secret)


def _aad(key_id, business_id, channel, provider):
    return b"|".join((_AAD_VERSION, key_id.encode(), str(business_id).encode(), channel.encode(), provider.encode()))


def accounts_of(db: Session, business_id: int) -> list[BusinessChannelAccount]:
    return list(db.execute(select(BusinessChannelAccount).where(BusinessChannelAccount.business_id == business_id)
                           .order_by(BusinessChannelAccount.channel)).scalars())


def save(db: Session, business_id: int, spec: Provider, sender: str, credentials: dict[str, str]) -> BusinessChannelAccount:
    """Insert or replace the salon's account for this channel; the caller commits."""
    key = _keyring()[0]
    nonce = os.urandom(12)
    plaintext = json.dumps(credentials, sort_keys=True).encode()
    ciphertext = _aesgcm(key.secret).encrypt(nonce, plaintext, _aad(key.key_id, business_id, spec.channel, spec.provider))
    row = db.execute(select(BusinessChannelAccount).where(
        BusinessChannelAccount.business_id == business_id, BusinessChannelAccount.channel == spec.channel,
    ).with_for_update()).scalar_one_or_none()
    if row is None:
        row = BusinessChannelAccount(business_id=business_id, channel=spec.channel)
        db.add(row)
    # new keys are unproven, whatever the old ones did
    row.provider, row.sender, row.status, row.last_error = spec.provider, sender, "unverified", None
    # a new bot token needs its webhook registered again
    row.webhook_secret_hash = None
    row.key_id, row.nonce, row.ciphertext = key.key_id, nonce, ciphertext
    db.flush()
    return row


def credentials_of(row: BusinessChannelAccount) -> dict[str, str]:
    """The salon's keys for a send; never for an API response."""
    keys = {key.key_id: key for key in _keyring()}
    key = keys.get(row.key_id)
    if key is None:
        raise ChannelKeysUnavailable("The key this account was saved with is gone")
    from cryptography.exceptions import InvalidTag
    try:
        plaintext = _aesgcm(key.secret).decrypt(bytes(row.nonce), bytes(row.ciphertext),
                                                _aad(key.key_id, row.business_id, row.channel, row.provider))
    except InvalidTag as exc:
        raise ChannelKeysUnavailable("The account keys do not open for this salon") from exc
    return json.loads(plaintext)


def credential_fields(row: BusinessChannelAccount) -> list[str]:
    """Which fields are set, for the form; the names come from the provider, not the blob."""
    spec = provider_for(row.channel, row.provider)
    return sorted(spec.credential_fields) if spec else []


# channels whose client messages may leave through the salon's account; on telegram only salon
# kinds do (see notification_templates), other telegram rows are the service bot talking to staff
SALON_SENT_CHANNELS = ("email", "sms", "whatsapp", "telegram", "instagram")


def transport_of(row: BusinessChannelAccount, business_name: str) -> NotificationTransport | None:
    """A transport speaking with the salon's keys, or None when this provider can't send yet."""
    credentials = credentials_of(row)
    if row.provider == "smtp":
        try:
            port = int(credentials["port"])
        except ValueError:
            port = 587
        return SmtpEmailTransport(SmtpConfig(credentials["host"], port, credentials["username"],
                                             credentials["password"], formataddr((business_name, row.sender))),
                                  name="salon_smtp")
    if row.provider == "bulkgate":
        return BulkGateTransport(BulkGateConfig(credentials["application_id"], credentials["application_token"],
                                                row.sender), name="salon_bulkgate")
    if row.provider == "telegram_bot":
        return TelegramBotTransport(credentials["bot_token"], name="salon_telegram")
    if row.provider == "twilio":
        from app.api.core.twilio_webhooks import webhook_url
        return TwilioTransport(TwilioConfig(credentials["account_sid"], credentials["auth_token"],
                                            row.sender, f"whatsapp:{row.sender}", webhook_url(row) or "",
                                            (row.options or {}).get("whatsapp_templates") or {}),
                               name="salon_twilio")
    if row.provider == "meta_instagram":
        return InstagramTransport(row.sender, credentials["access_token"])
    return None


def _business_transport(db: Session, business_id: int) -> NotificationTransport | None:
    """C11: the salon's bot answering for the owner's account, once the owner accepted the connection."""
    if settings.pilot_mode_enabled:
        return None
    from app.api.core import salon_telegram
    row = salon_telegram.working_bot(db, business_id)
    business = salon_telegram.business_of(row) if row else None
    if row is None or not business or business.get("status") != "active" or not business.get("can_reply"):
        return None
    try:
        token = credentials_of(row)["bot_token"]
    except ChannelKeysUnavailable:
        logger.error("Channel account %s of business %s can't be opened", row.id, business_id)
        return None
    return TelegramBotTransport(token, name="salon_tg_business", business_connection_id=business["connection_id"])


def salon_transport(db: Session, business_id: int, channel: str) -> NotificationTransport | None:
    """The salon's verified account for this channel; None - the platform sends as before."""
    if channel == "tg_business":
        return _business_transport(db, business_id)
    if channel not in SALON_SENT_CHANNELS:
        return None
    # the pilot sends no SMS or WhatsApp at all, whoever's keys they would use
    if settings.pilot_mode_enabled and channel != "email":
        return None
    row = db.execute(select(BusinessChannelAccount).where(
        BusinessChannelAccount.business_id == business_id, BusinessChannelAccount.channel == channel,
        BusinessChannelAccount.status == "verified",
    )).scalar_one_or_none()
    if row is None or (channel == "telegram" and not row.webhook_secret_hash):
        return None
    from app.db.models.business import Business
    business = db.get(Business, business_id)
    try:
        return transport_of(row, business.name if business else "")
    except ChannelKeysUnavailable:
        # a lost key must not stop the salon's reminders; the platform sender takes over
        logger.error("Channel account %s of business %s can't be opened; the platform sends instead",
                     row.id, business_id)
        return None
