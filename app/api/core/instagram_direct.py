"""Instagram Direct through the salon's own Meta app (C12, decision 23.12).

Until Xtrix has its own Meta app (C0, Meta Tech Provider) a salon creates one itself, the way it plugs in its own
Twilio: the Instagram professional account's id is the sender, the keys are the account's access token and the
app secret. The webhook address carries a secret (an HMAC of the account id, like Twilio's) only to find the
account; Meta checks the address with a GET carrying our verify token, and signs every POST with
X-Hub-Signature-256 - HMAC-SHA256 of the raw body with the app secret. Only text messages to this account land in
the inbox; echoes of the salon's own answers, reactions, reads and anything for another account are ignored.
"""
import hashlib
import hmac
from typing import Optional

import requests
from sqlalchemy.orm import Session

from app.api.core.config import settings
from app.api.core.logger import logger
from app.api.core.notification_transport import INSTAGRAM_API_URL, DeliveryResult
from app.db.models.business_channel_account import BusinessChannelAccount

PROVIDER = "meta_instagram"


def _token(account_id: int, purpose: str) -> str:
    return hmac.new(settings.jwt_secret.encode(), f"instagram-{purpose}:{account_id}".encode(),
                    hashlib.sha256).hexdigest()[:40]


def webhook_url(row: BusinessChannelAccount) -> Optional[str]:
    if row.provider != PROVIDER or not settings.public_api_url.strip():
        return None
    return f"{settings.public_api_url.rstrip('/')}/public/instagram/{row.id}/{_token(row.id, 'webhook')}"


def verify_token(row: BusinessChannelAccount) -> Optional[str]:
    """What the owner types into the app's webhook settings next to the address."""
    return _token(row.id, "verify") if row.provider == PROVIDER else None


def token_matches(account_id: int, given: str) -> bool:
    return hmac.compare_digest(_token(account_id, "webhook"), given)


def verify_token_matches(account_id: int, given: str) -> bool:
    return bool(given) and hmac.compare_digest(_token(account_id, "verify"), given)


def signature_valid(app_secret: str, body: bytes, header: str) -> bool:
    expected = "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return bool(header) and hmac.compare_digest(expected, header)


def handle(db: Session, account: BusinessChannelAccount, payload: dict) -> int:
    """Incoming Direct messages of this account into the inbox; how many landed. The caller commits."""
    if not isinstance(payload, dict) or payload.get("object") != "instagram":
        return 0
    from app.api.core import inbox

    landed = 0
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for event in entry.get("messaging") or []:
            if not isinstance(event, dict):
                continue
            message = event.get("message") or {}
            sender = str((event.get("sender") or {}).get("id") or "")
            recipient = str((event.get("recipient") or {}).get("id") or "")
            text = (message.get("text") or "").strip() if isinstance(message, dict) else ""
            if not text or message.get("is_echo") or recipient != account.sender:
                continue
            if not sender.isdigit() or sender == account.sender:
                continue
            inbox.record_inbound(db, account.business_id, "instagram", sender, text, title=f"Instagram {sender[-6:]}")
            landed += 1
    return landed


def check_account(row: BusinessChannelAccount, credentials: dict[str, str]) -> DeliveryResult:
    """The test button: Meta confirms the token belongs to this account. Nothing is written to anyone."""
    try:
        resp = requests.get(f"{INSTAGRAM_API_URL}/me", params={"fields": "user_id,username"},
                            headers={"Authorization": f"Bearer {credentials['access_token']}"}, timeout=10)
    except Exception as exc:
        logger.error("Instagram check exception: %s", type(exc).__name__)
        return DeliveryResult("failed", PROVIDER, error=f"instagram_error:{type(exc).__name__}")
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if not 200 <= resp.status_code < 300:
        return DeliveryResult("failed", PROVIDER, error=f"instagram_http:{resp.status_code}")
    if str(body.get("user_id") or "") != row.sender:
        return DeliveryResult("failed", PROVIDER, error="instagram_account_mismatch")
    return DeliveryResult("sent", PROVIDER)
