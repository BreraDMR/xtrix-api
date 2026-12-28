"""BulkGate delivery reports and incoming SMS for a salon's own account (C7).

BulkGate calls a GET webhook without any signature, so the address itself carries a secret:
an HMAC of the account id with the server's key. It can be shown to the owner at any time and
is never stored. Reports only touch the outbox rows of the account's own salon; the platform's own application
has an address of its own, for the rows that left through it.
"""
import hashlib
import hmac
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.core import sms_balance
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.client import Client
from app.db.models.notification_outbox import NotificationOutbox

PROVIDER = "salon_bulkgate"
_FINAL = {"1": "delivered", "3": "undelivered"}


def report_token(account_id: int) -> str:
    key = settings.jwt_secret.encode()
    return hmac.new(key, f"bulkgate-reports:{account_id}".encode(), hashlib.sha256).hexdigest()[:40]


def report_url(row: BusinessChannelAccount) -> Optional[str]:
    if row.provider != "bulkgate" or not settings.public_api_url.strip():
        return None
    return f"{settings.public_api_url.rstrip('/')}/public/bulkgate/{row.id}/{report_token(row.id)}"


def token_matches(account_id: int, given: str) -> bool:
    return hmac.compare_digest(report_token(account_id), given)


def platform_token() -> str:
    key = settings.jwt_secret.encode()
    return hmac.new(key, b"bulkgate-reports:platform", hashlib.sha256).hexdigest()[:40]


def platform_url() -> Optional[str]:
    """The address for the platform's own application (XT-1229); scripts/bulkgate_report_url.py prints it."""
    if not settings.public_api_url.strip():
        return None
    return f"{settings.public_api_url.strip().rstrip('/')}/public/bulkgate/platform/{platform_token()}"


def platform_token_matches(given: str) -> bool:
    return hmac.compare_digest(platform_token().encode(), given.encode())


def handle_platform(db: Session, params: dict) -> None:
    """One report for a message sent through the platform's account. The caller commits.

    Answers to that number belong to no salon, so incoming SMS are ignored.
    """
    status, sms_id = str(params.get("status") or ""), str(params.get("smsID") or "")
    if status not in _FINAL or not sms_id:
        return
    # the row lock puts two copies of one report in a line
    rows = db.execute(select(NotificationOutbox).where(
        NotificationOutbox.channel == "sms", NotificationOutbox.provider == sms_balance.PROVIDER,
        NotificationOutbox.provider_message_id == sms_id).with_for_update()).scalars().all()
    for row in rows:
        row.delivery_status = _FINAL[status]
        row.delivered_at = utcnow() if status == "1" else None
        row.updated_at = utcnow()
        if status == "3":
            sms_balance.give_back(db, row.id)


def _client_by_phone(db: Session, business_id: int, phone: str) -> Optional[int]:
    from app.api.core.permissions import get_business_client_ids

    ids = get_business_client_ids(db, business_id) or set()
    if not ids:
        return None
    return db.execute(select(Client.id).where(
        Client.id.in_(ids), Client.contact_phone.in_((phone, phone.lstrip("+"))),
    ).order_by(Client.id).limit(1)).scalar_one_or_none()


def handle(db: Session, account: BusinessChannelAccount, params: dict) -> None:
    """One report or incoming SMS; anything else is ignored. The caller commits."""
    status = str(params.get("status") or "")
    if status in _FINAL:
        sms_id = str(params.get("smsID") or "")
        if not sms_id:
            return
        db.execute(update(NotificationOutbox).where(
            NotificationOutbox.business_id == account.business_id, NotificationOutbox.channel == "sms",
            NotificationOutbox.provider == PROVIDER, NotificationOutbox.provider_message_id == sms_id,
        ).values(delivery_status=_FINAL[status], delivered_at=utcnow() if status == "1" else None,
                 updated_at=utcnow()))
        return
    if status == "10":
        sender = str(params.get("from") or "").strip().lstrip("+")
        text = str(params.get("message") or "").strip()
        if not sender.isdigit() or not text:
            return
        from app.api.core import inbox

        phone = f"+{sender}"
        inbox.record_inbound(db, account.business_id, "sms", phone, text, title=phone,
                             client_id=_client_by_phone(db, account.business_id, phone))
