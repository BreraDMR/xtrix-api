"""R22: the salon's outgoing webhooks - "visit created / changed / cancelled", signed with the hook's secret.

Events are queued in the same transaction as the visit change (an ORM after_flush hook, so every path that
saves a visit through the session is covered; bulk UPDATE statements are not). The body carries ids only:
the receiver reads the details with the salon's API key. The worker delivers the queue with retries.

Signature: header X-Xtrix-Signature = "sha256=" + HMAC-SHA256(secret, f"{X-Xtrix-Timestamp}." + body).
"""
import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
from datetime import timedelta
from typing import Callable, Iterable, Optional
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import event, insert, inspect, select
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.logger import logger
from app.db.models.salon_api import SalonWebhook, SalonWebhookDelivery
from app.db.models.visit import Visit

EVENTS = ("visit.created", "visit.updated", "visit.cancelled")
MAX_HOOKS = 5
MAX_ATTEMPTS = 8
TIMEOUT_SECONDS = 5
# 1 min, 2, 4 ... capped at 6 hours
_BACKOFF_CAP = timedelta(hours=6)
# what a receiver cares about; reminder marks and other bookkeeping don't make an event
_WATCHED = ("client_id", "specialist_id", "service_id", "date_start", "date_end", "service_name", "price",
            "currency_snapshot", "status", "client_confirmed_at")
_BLOCKED_HOSTS = ("localhost", "localhost.localdomain")
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")


def new_secret() -> str:
    return secrets.token_hex(32)


def _private(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return not ip.is_global or ip.is_multicast


def url_problem(url: str) -> Optional[str]:
    """Why the URL can't be a webhook, or None. Only public https; names are checked again at delivery."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "not a URL"
    if parts.scheme != "https" or not parts.hostname:
        return "only https:// URLs"
    if parts.username or parts.password:
        return "no credentials in the URL"
    host = parts.hostname.rstrip(".").lower()
    if host in _BLOCKED_HOSTS or host.endswith(_BLOCKED_SUFFIXES):
        return "not a public address"
    try:
        if _private(host):
            return "not a public address"
    except ValueError:
        if "." not in host:
            return "not a public address"
    return None


def sign(secret: str, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


# --- queueing --------------------------------------------------------------------------------------------

def _visit_event(session: Session, visit: Visit, created: bool) -> Optional[str]:
    if created:
        return "visit.created"
    state = inspect(visit)
    status = state.attrs.status.history
    deleted = state.attrs.deleted_at.history
    if (status.added and status.added[0] == "cancelled" and "cancelled" not in (status.deleted or ())) or (
            deleted.added and deleted.added[0] is not None and not deleted.deleted):
        return "visit.cancelled"
    if any(state.attrs[name].history.has_changes() for name in _WATCHED):
        return "visit.updated"
    return None


@event.listens_for(Session, "after_flush")
def _queue_visit_events(session: Session, _flush_context) -> None:
    changes: list[tuple[Visit, str]] = []
    for obj in session.new:
        if isinstance(obj, Visit) and obj.business_id is not None:
            changes.append((obj, "visit.created"))
    for obj in session.dirty:
        if isinstance(obj, Visit) and obj.business_id is not None and obj not in session.new:
            kind = _visit_event(session, obj, created=False)
            if kind:
                changes.append((obj, kind))
    if not changes:
        return
    connection = session.connection()
    business_ids = {visit.business_id for visit, _kind in changes}
    hooks = connection.execute(
        select(SalonWebhook.id, SalonWebhook.business_id, SalonWebhook.events)
        .where(SalonWebhook.business_id.in_(business_ids), SalonWebhook.is_active.is_(True))
    ).all()
    if not hooks:
        return
    now = utcnow()
    rows = []
    for visit, kind in changes:
        for hook_id, business_id, events in hooks:
            if business_id != visit.business_id or kind not in (events or ()):
                continue
            rows.append({
                "webhook_id": hook_id, "event": kind, "status": "pending", "attempts": 0,
                "next_attempt_at": now, "created_at": now,
                "payload": {"event": kind, "occurred_at": now.isoformat() + "Z", "business_id": business_id,
                            "data": {"visit_id": visit.id, "status": visit.status or "planned"}},
            })
    if rows:
        connection.execute(insert(SalonWebhookDelivery), rows)


# --- delivery --------------------------------------------------------------------------------------------

def _resolve(host: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)]


def _pinned_target(url: str, address: str) -> tuple[str, str, str]:
    """The URL with the checked address in place of the name, the Host header and the TLS name (SNI)."""
    parts = urlsplit(url)
    name = parts.hostname or ""
    ip = f"[{address}]" if ":" in address else address
    port = f":{parts.port}" if parts.port else ""
    target = urlunsplit((parts.scheme, f"{ip}{port}", parts.path or "/", parts.query, ""))
    return target, f"{name}{port}", name


def _post(url: str, body: bytes, headers: dict, address: str, *, transport=None) -> int:
    """POST to `address`, the one already checked to be public, so DNS can't swap it in between (rebinding).
    The certificate is still checked against the name: it goes as SNI."""
    import httpx

    target, host, name = _pinned_target(url, address)
    with httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False, transport=transport) as session:
        request = session.build_request("POST", target, content=body, headers={**headers, "Host": host},
                                        extensions={"sni_hostname": name})
        return session.send(request).status_code


def _public_address(url: str, resolve: Callable[[str], Iterable[str]]) -> Optional[str]:
    """One address of the URL's name when every address it has is public, else None."""
    host = urlsplit(url).hostname or ""
    try:
        addresses = list(resolve(host))
    except OSError:
        return None
    if not addresses or any(_private(address) for address in addresses):
        return None
    return addresses[0]


def deliver_pending(db: Session, *, limit: int = 50, post: Callable[[str, bytes, dict, str], int] = _post,
                    resolve: Callable[[str], Iterable[str]] = _resolve) -> dict:
    now = utcnow()
    stats = {"sent": 0, "retried": 0, "failed": 0}
    rows = (db.query(SalonWebhookDelivery)
            .filter(SalonWebhookDelivery.status == "pending", SalonWebhookDelivery.next_attempt_at <= now)
            .order_by(SalonWebhookDelivery.id).limit(limit).with_for_update(skip_locked=True).all())
    for row in rows:
        hook = db.get(SalonWebhook, row.webhook_id)
        if hook is None or not hook.is_active:
            row.status = "failed"
            stats["failed"] += 1
            continue
        code: Optional[int] = None
        error: Optional[str] = None
        address = None if url_problem(hook.url) else _public_address(hook.url, resolve)
        if address is None:
            error = "address is not public"
        else:
            body = json.dumps({"id": row.id, **row.payload}, separators=(",", ":"), ensure_ascii=False).encode()
            timestamp = str(int(now.timestamp()))
            headers = {"Content-Type": "application/json", "User-Agent": "Xtrix-Webhooks/1",
                       "X-Xtrix-Event": row.event, "X-Xtrix-Delivery": str(row.id),
                       "X-Xtrix-Timestamp": timestamp, "X-Xtrix-Signature": sign(hook.secret, timestamp, body)}
            try:
                code = post(hook.url, body, headers, address)
            except Exception as exc:  # network trouble is the receiver's state, not ours
                error = type(exc).__name__
        row.attempts += 1
        row.response_code = code
        hook.last_attempt_at = now
        if code is not None and 200 <= code < 300:
            row.status, row.sent_at = "sent", now
            hook.last_status, hook.last_error = "ok", None
            stats["sent"] += 1
            continue
        hook.last_status, hook.last_error = "error", (error or f"HTTP {code}")[:200]
        if row.attempts >= MAX_ATTEMPTS:
            row.status = "failed"
            stats["failed"] += 1
        else:
            row.next_attempt_at = now + min(timedelta(minutes=2 ** (row.attempts - 1)), _BACKOFF_CAP)
            stats["retried"] += 1
    db.commit()
    return stats


def run_scheduled() -> dict:
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        return deliver_pending(db)
    except Exception as exc:
        logger.error(f"webhook delivery round failed: {exc}", exc_info=True)
        db.rollback()
        return {"error": type(exc).__name__}
    finally:
        db.close()
