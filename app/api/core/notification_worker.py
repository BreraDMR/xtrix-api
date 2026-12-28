"""Outbox delivery: claim a batch under a lease, send, and record what the provider said.

Rows are claimed with SELECT ... FOR UPDATE SKIP LOCKED and committed as ``processing``
before any network call, so a second worker skips them. A crashed worker leaves the row
processing until the lease expires; another worker then picks it up. The provider message id
is stored before the final status. A crash after provider acceptance but before that commit
can still leave an uncertain delivery; external exactly-once delivery is not guaranteed.
"""
from datetime import datetime, timedelta
from typing import Callable, Collection, Optional

from sqlalchemy import and_, or_, text
from sqlalchemy.orm import Session

from app.api.core import channel_chain, message_routes, notification_events, notification_preferences
from app.api.core import campaign_service, notification_push
from app.api.core.client_portal_email import KIND as CLIENT_PORTAL_KIND
from app.api.core.clock import utcnow
from app.api.core.notification_transport import DeliveryResult
from app.db.models.notification_outbox import NotificationOutbox
from app.db.session import engine

LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 5
BATCH_SIZE = 20
BACKOFF_BASE = timedelta(minutes=5)
BACKOFF_CAP = timedelta(hours=1)

SendFunc = Callable[[NotificationOutbox], DeliveryResult]


def _backoff(attempts: int) -> timedelta:
    delay = BACKOFF_BASE * (2 ** max(0, attempts - 1))
    return min(delay, BACKOFF_CAP)


def _error(result: DeliveryResult) -> str:
    text = result.error or result.status
    return text[:500]


class _DeliveryLocks:
    """Session locks fence live sends without holding a row lock across the network."""
    def __init__(self):
        self.connection = engine.connect()
        self.ids = set()

    def acquire(self, message_id: int) -> bool:
        if message_id in self.ids:
            return True
        acquired = self.connection.execute(text(
            "SELECT pg_try_advisory_lock(hashtextextended(:key,0))"
        ), {"key": f"outbox-delivery:{message_id}"}).scalar()
        self.connection.commit()
        if acquired:
            self.ids.add(message_id)
        return bool(acquired)

    def close(self):
        if self.connection is None:
            return
        try:
            for message_id in self.ids:
                self.connection.execute(text(
                    "SELECT pg_advisory_unlock(hashtextextended(:key,0))"
                ), {"key": f"outbox-delivery:{message_id}"})
            self.connection.commit()
        except Exception:
            self.connection.invalidate()
        finally:
            self.connection.close()
            self.connection = None
            self.ids.clear()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def claim_batch(
    db: Session,
    now: Optional[datetime] = None,
    limit: int = BATCH_SIZE,
    max_attempts: int = MAX_ATTEMPTS,
    lease: timedelta = LEASE,
) -> list[int]:
    return list(claim_leases(db, now=now, limit=limit, max_attempts=max_attempts, lease=lease))


def claim_leases(
    db: Session, now: Optional[datetime] = None, limit: int = BATCH_SIZE,
    max_attempts: int = MAX_ATTEMPTS, lease: timedelta = LEASE,
    _locks: Optional[_DeliveryLocks] = None, only_ids: Optional[Collection[int]] = None,
) -> dict[int, int]:
    if _locks is None:
        with _DeliveryLocks() as locks:
            return _claim_leases_locked(db, now, limit, max_attempts, lease, locks, only_ids)
    return _claim_leases_locked(db, now, limit, max_attempts, lease, _locks, only_ids)


def _claim_leases_locked(db, now, limit, max_attempts, lease, locks, only_ids=None):
    now = now or utcnow()
    expired_query = db.query(NotificationOutbox).filter(
        NotificationOutbox.status == "processing",
        NotificationOutbox.locked_until.isnot(None),
        NotificationOutbox.locked_until < now,
    )
    if only_ids is not None:
        expired_query = expired_query.filter(NotificationOutbox.id.in_(list(only_ids)))
    expired = expired_query.with_for_update(skip_locked=True).all()
    for row in expired:
        if not locks.acquire(row.id):
            continue
        if row.provider_message_id:
            _finish_sent(row, row.provider or "unknown", row.provider_message_id, now)
        elif (row.attempts or 0) >= max_attempts:
            # the worker died on its last allowed attempt; retrying would exceed the limit
            row.status = "failed"
            row.last_error = row.last_error or "lease_expired"
            row.locked_until = None
            row.updated_at = now

    due = db.query(NotificationOutbox)
    if only_ids is not None:
        due = due.filter(NotificationOutbox.id.in_(list(only_ids)))
    rows = (
        due
        .filter(
            NotificationOutbox.attempts < max_attempts,
            NotificationOutbox.scheduled_at <= now,
            or_(
                NotificationOutbox.status == "pending",
                and_(
                    NotificationOutbox.status == "processing",
                    NotificationOutbox.locked_until.isnot(None),
                    NotificationOutbox.locked_until < now,
                ),
            ),
        )
        .order_by(NotificationOutbox.scheduled_at, NotificationOutbox.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
        .all()
    )
    leases: dict[int, int] = {}
    for row in rows:
        if not locks.acquire(row.id):
            continue
        row.status = "processing"
        row.locked_until = now + lease
        row.attempts = (row.attempts or 0) + 1
        row.updated_at = now
        leases[row.id] = row.attempts
    db.commit()
    return leases


def _still_ours(db: Session, message_id: int, ticket: int, allow_cancelled: bool = False) -> Optional[NotificationOutbox]:
    row = db.query(NotificationOutbox).filter(NotificationOutbox.id == message_id).populate_existing().first()
    if row is None or row.status not in ({"processing", "cancelled"} if allow_cancelled else {"processing"}) or row.attempts != ticket:
        return None
    return row


def _finish_sent(row: NotificationOutbox, provider: str, provider_message_id: Optional[str], now: datetime) -> None:
    row.status = "sent"
    row.provider = provider
    row.provider_message_id = provider_message_id
    row.locked_until = None
    row.last_error = None
    row.sent_at = now
    row.updated_at = now


def run_once(
    db: Session,
    send: SendFunc,
    now: Optional[datetime] = None,
    limit: int = BATCH_SIZE,
    max_attempts: int = MAX_ATTEMPTS,
    only_ids: Optional[Collection[int]] = None,
) -> dict[str, int]:
    with _DeliveryLocks() as locks:
        return _run_once_locked(db, send, now, limit, max_attempts, locks, only_ids)


def _salon_kinds() -> frozenset:
    # imported late: the templates module pulls in the worker's neighbours
    from app.api.core.notification_templates import SALON_KINDS
    return SALON_KINDS


def _run_once_locked(db, send, now, limit, max_attempts, locks, only_ids=None):
    now = now or utcnow()
    leases = claim_leases(db, now=now, limit=limit, max_attempts=max_attempts, _locks=locks, only_ids=only_ids)
    stats: dict[str, int] = {
        "claimed": len(leases),
        "sent": 0,
        "captured": 0,
        "retried": 0,
        "failed": 0,
        "skipped": 0,
        "cancelled": 0,
        "lost": 0,
    }
    for message_id, ticket in leases.items():
        row = db.get(NotificationOutbox, message_id)
        if row is None:
            continue
        # see a cancellation that happened after the claim committed the lease
        db.refresh(row)
        if row.status == "cancelled":
            stats["cancelled"] += 1
            continue
        if row.status != "processing" or row.attempts != ticket:
            # our lease ran out and another worker owns (or already finished) this row
            stats["lost"] += 1
            continue
        if row.provider_message_id:
            # the provider already accepted this message before the previous worker stopped
            _finish_sent(row, row.provider or "unknown", row.provider_message_id, now)
            db.commit()
            stats["sent"] += 1
            continue
        if row.kind == campaign_service.KIND:
            blocked = campaign_service.campaign_delivery_block(db, row)
            if blocked is not None:
                # withdrawn consent or an owner's cancel must win over a queued message
                row.status = "cancelled"
                row.locked_until = None
                row.last_error = blocked
                row.updated_at = now
                db.commit()
                stats["cancelled"] += 1
                continue
        if row.kind == notification_events.KIND_REMINDER and not notification_events.reminder_still_due(db, row):
            # cancel/reschedule only drop pending rows, so a row we already hold is checked here
            row.status = "cancelled"
            row.locked_until = None
            row.last_error = "visit_changed"
            row.updated_at = now
            db.commit()
            stats["cancelled"] += 1
            continue
        if row.channel == notification_push.CHANNEL:
            # logout, an unregistered phone or a revoked grant may have landed after queueing
            blocked = None if notification_push.still_deliverable(db, row) else "device_gone"
        else:
            # account-level messages (password reset) and client sign-in links are transactional:
            # a business reminder switch must not block access to the visitor's own cabinet
            channel = (
                row.channel
                if row.business_id is None or row.kind == CLIENT_PORTAL_KIND
                else notification_preferences.enabled_channel(db, row.business_id)
            )
            # the Telegram copy of a salon message follows the main switch, not the chosen channel
            salon_chat = row.channel == "telegram" and row.kind in _salon_kinds()
            # C4, XT-1228: SMS and WhatsApp of a message route, while the route still says so
            chained = channel_chain.is_chain_row(row)
            blocked = ("notifications_disabled"
                       if channel is None or (row.channel != channel and not salon_chat and not chained) else None)
            if blocked is None and message_routes.is_off(db, row.business_id, row.kind):
                blocked = "message_off"
            if (blocked is None and (row.payload or {}).get("source") == notification_events.SOURCE_CRM
                    and not notification_events.crm_messages_on(db, row.business_id)):
                # the salon switched CRM visit messages off after this one was queued
                blocked = "notifications_disabled"
            closed = channel_chain.gate(db, row) if blocked is None and chained else None
            if closed is not None and closed[0] == "skipped":
                # this channel is out; the chain round hands the message on to the free ones
                row.status, row.last_error, row.locked_until, row.updated_at = "skipped", closed[1], None, now
                db.commit()
                stats["skipped"] += 1
                continue
            if closed is not None:
                blocked = closed[1]
        if blocked is not None:
            # the owner turned notifications off after this message was queued
            row.status = "cancelled"
            row.locked_until = None
            row.last_error = blocked
            row.updated_at = now
            db.commit()
            stats["cancelled"] += 1
            continue
        if _still_ours(db, message_id, ticket) is None:
            stats["lost"] += 1
            continue
        try:
            result = send(row)
        except Exception as exc:
            result = DeliveryResult("failed", "worker", error=f"send_error:{type(exc).__name__}")
        row = _still_ours(db, message_id, ticket, allow_cancelled=True)
        if row is None:
            stats["lost"] += 1
            continue
        if row.status == "cancelled" and result.status != "sent":
            if result.error == "gmail_delivery_uncertain":
                row.last_error = result.error
                db.commit()
            stats["cancelled"] += 1
            continue
        # A cancellation cannot recall a message already accepted by the provider.
        if result.status == "sent":
            row.provider = result.provider
            row.provider_message_id = result.provider_message_id
            row.updated_at = now
            # make the provider id durable before the final status: a later crash must not resend
            db.commit()
            row = db.get(NotificationOutbox, message_id)
            if row is None:
                continue
            _finish_sent(row, result.provider, result.provider_message_id, now)
            db.commit()
            stats["sent"] += 1
        elif result.error == "gmail_delivery_uncertain":
            # Acceptance may have happened. Leave this for reconciliation, never auto-resend.
            row.status = "failed"
            row.provider = result.provider
            row.locked_until = None
            row.last_error = result.error
            row.updated_at = now
            db.commit()
            stats["failed"] += 1
        elif result.status == "captured":
            row.status = "captured"
            row.provider = result.provider
            row.locked_until = None
            row.updated_at = now
            db.commit()
            stats["captured"] += 1
        elif result.status == "skipped":
            row.status = "skipped"
            row.provider = result.provider
            row.locked_until = None
            row.last_error = _error(result)
            row.updated_at = now
            db.commit()
            stats["skipped"] += 1
        else:
            row.provider = result.provider
            row.last_error = _error(result)
            row.locked_until = None
            row.updated_at = now
            if (row.attempts or 0) >= max_attempts:
                row.status = "failed"
                stats["failed"] += 1
            else:
                row.status = "pending"
                row.scheduled_at = now + _backoff(row.attempts or 1)
                stats["retried"] += 1
            db.commit()
    return stats


def requeue_failed(db: Session, message_id: int, business_id: int) -> bool:
    row = (
        db.query(NotificationOutbox)
        .filter(
            NotificationOutbox.id == message_id,
            NotificationOutbox.business_id == business_id,
            NotificationOutbox.status.in_(("failed", "skipped")),
        )
        .first()
    )
    if not row or row.provider_message_id or row.channel == notification_push.CHANNEL:
        # a phone reminder that failed is not worth a manual retry: its moment has passed
        return False
    row.status = "pending"
    row.attempts = 0
    row.locked_until = None
    row.scheduled_at = utcnow()
    row.last_error = None
    row.updated_at = utcnow()
    db.commit()
    return True


def deliver_now(db: Session, event_keys: Collection[str]) -> dict[str, int]:
    """Try these messages right after the request committed them, instead of waiting for the worker.

    Same claim, lease and gates as a normal run, so a worker running next to us can't send
    them twice. Anything that fails here stays in the outbox and the worker retries it.
    """
    from app.api.core import notification_templates
    from app.api.core.config import settings
    from app.api.core.logger import logger

    empty = {"claimed": 0}
    if not settings.notification_immediate_delivery or not event_keys:
        return empty
    try:
        if db.new or db.dirty or db.deleted:
            # never commit someone else's half-done work from inside the claim
            raise ValueError("pending changes in the session")
        ids = [row[0] for row in db.query(NotificationOutbox.id).filter(
            NotificationOutbox.event_key.in_(list(event_keys)),
            NotificationOutbox.status == "pending",
        ).all()]
        if not ids:
            return empty
        return run_once(db, lambda row: notification_templates.send_outbox_message(db, row),
                        limit=len(ids), only_ids=ids)
    except Exception as exc:
        db.rollback()
        logger.warning("immediate delivery left for the worker: %s", type(exc).__name__)
        return empty


def deliver_detached(event_keys: Collection[str]) -> dict[str, int]:
    """deliver_now() on its own session, for a background task that runs after the response."""
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        return deliver_now(db, event_keys)
    finally:
        db.close()
