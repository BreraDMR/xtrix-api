"""Twilio's webhook for a salon's own account (C6, WhatsApp through Twilio - decision 06.12).

Twilio POSTs incoming messages and status callbacks. The address carries a secret (an HMAC of the account id,
like BulkGate's) only to find the account; trust comes from X-Twilio-Signature: base64 HMAC-SHA1 with the salon's
auth token over the exact address plus every posted field, sorted by name, as key + value. Requests for another
Twilio account (AccountSid) are ignored.
"""
import base64
import hashlib
import hmac
from typing import Optional

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.notification_outbox import NotificationOutbox

PROVIDER = "salon_twilio"
# Twilio's final statuses; read is delivered and seen
_FINAL = {"delivered": "delivered", "read": "delivered", "undelivered": "undelivered", "failed": "undelivered"}


def _token(account_id: int) -> str:
    return hmac.new(settings.jwt_secret.encode(), f"twilio-webhook:{account_id}".encode(), hashlib.sha256).hexdigest()[:40]


def webhook_url(row: BusinessChannelAccount) -> Optional[str]:
    if row.provider != "twilio" or not settings.public_api_url.strip():
        return None
    return f"{settings.public_api_url.rstrip('/')}/public/twilio/{row.id}/{_token(row.id)}"


def token_matches(account_id: int, given: str) -> bool:
    return hmac.compare_digest(_token(account_id), given)


def signature_valid(auth_token: str, url: str, fields: dict, signature: str) -> bool:
    payload = url + "".join(f"{key}{fields[key]}" for key in sorted(fields))
    expected = base64.b64encode(hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()).decode()
    return bool(signature) and hmac.compare_digest(expected, signature)


def _phone(address: str) -> Optional[str]:
    number = address.removeprefix("whatsapp:").strip()
    return number if number.startswith("+") and number[1:].isdigit() else None


def handle(db: Session, account: BusinessChannelAccount, fields: dict, account_sid: str) -> None:
    """One status callback or incoming message of this account; anything else is ignored. The caller commits."""
    if fields.get("AccountSid") != account_sid:
        return
    status = fields.get("MessageStatus")
    if status:
        final = _FINAL.get(status)
        sid = fields.get("MessageSid")
        if final and sid:
            db.execute(update(NotificationOutbox).where(
                NotificationOutbox.business_id == account.business_id, NotificationOutbox.channel == account.channel,
                NotificationOutbox.provider == PROVIDER, NotificationOutbox.provider_message_id == sid,
            ).values(delivery_status=final, delivered_at=utcnow() if final == "delivered" else None, updated_at=utcnow()))
        return
    phone = _phone(fields.get("From") or "")
    text = (fields.get("Body") or "").strip()
    if not phone or not text:
        return
    from app.api.core import inbox
    from app.api.core.bulkgate_reports import _client_by_phone

    inbox.record_inbound(db, account.business_id, account.channel, phone, text, title=phone,
                         client_id=_client_by_phone(db, account.business_id, phone))
