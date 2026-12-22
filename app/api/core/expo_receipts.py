"""Expo push receipts (W19).

A ticket from Expo only says it took the message. The receipt, ready after a few minutes and kept for 24 hours,
says whether Apple or Google accepted it. About 15 minutes after a reminder went out this job asks for the
receipts of sent pushes that have none yet:

- ok - `delivery_status = delivered` (handed to the phone's push service; the phone may still be off);
- an error - `undelivered` with `expo_receipt:<code>` in `last_error`;
- DeviceNotRegistered - also forget the phone, as a refused ticket does: the app is gone from it.

A receipt not ready yet is asked again next round; Expo trouble changes nothing and is retried. No new columns:
the outbox already has the provider's message id and the delivery status.
"""
from datetime import datetime, timedelta
from typing import Optional

import requests
from sqlalchemy.orm import Session

from app.api.core import notification_push
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.logger import logger
from app.db.models.notification_outbox import NotificationOutbox

EXPO_RECEIPTS_URL = "https://exp.host/--/api/v2/push/getReceipts"
WAIT = timedelta(minutes=15)
KEPT = timedelta(hours=24)
BATCH = 1000  # Expo takes up to 1000 ids per request


def _ask(ids: list[str]) -> Optional[dict]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    access_token = settings.expo_push_access_token.get_secret_value()
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    try:
        resp = requests.post(EXPO_RECEIPTS_URL, json={"ids": ids}, headers=headers, timeout=10)
    except Exception as exc:
        logger.error("Expo receipts request failed: %s", exc)
        return None
    if not 200 <= resp.status_code < 300:
        logger.error("Expo receipts request failed: HTTP %s", resp.status_code)
        return None
    try:
        data = resp.json().get("data")
    except (ValueError, AttributeError):
        return None
    return data if isinstance(data, dict) else None


def run(db: Session, now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    rows = (db.query(NotificationOutbox)
            .filter(NotificationOutbox.channel == notification_push.CHANNEL, NotificationOutbox.provider == "expo",
                    NotificationOutbox.status == "sent", NotificationOutbox.provider_message_id.isnot(None),
                    NotificationOutbox.delivery_status.is_(None),
                    NotificationOutbox.sent_at <= now - WAIT, NotificationOutbox.sent_at > now - KEPT)
            .order_by(NotificationOutbox.sent_at).limit(BATCH * 5).all())
    stats = {"delivered": 0, "undelivered": 0, "forgotten": 0, "waiting": 0}
    for start in range(0, len(rows), BATCH):
        batch = rows[start:start + BATCH]
        receipts = _ask([row.provider_message_id for row in batch])
        if receipts is None:
            stats["waiting"] += len(batch)
            continue
        gone: set[str] = set()
        for row in batch:
            receipt = receipts.get(row.provider_message_id)
            if not isinstance(receipt, dict):
                stats["waiting"] += 1
                continue
            row.updated_at = now
            if receipt.get("status") == "ok":
                row.delivery_status, row.delivered_at = "delivered", now
                stats["delivered"] += 1
                continue
            code = str((receipt.get("details") or {}).get("error") or "unknown")
            row.delivery_status, row.last_error = "undelivered", f"expo_receipt:{code}"[:500]
            stats["undelivered"] += 1
            if code == "DeviceNotRegistered":
                gone.add(row.recipient)
        db.flush()
        # after the statuses: forgetting a phone also wipes its address from the queue
        for token in gone:
            notification_push.forget(db, token)
            stats["forgotten"] += 1
        db.commit()
    return stats


def run_scheduled() -> dict:
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        return run(db)
    finally:
        db.close()
