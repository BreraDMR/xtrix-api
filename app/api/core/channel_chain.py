"""The channel chain for visit messages (C4, decision 23.12).

The salon lists the channels a visit message may fall back to - WhatsApp and SMS, through its own verified
accounts only (C1, C6, C7); the platform never sends them. A client with neither an e-mail nor a chat with the
salon's bot gets the message on the first channel of the chain right away. Otherwise every round looks at the
salon's visit messages of the last two days, grouped by the message (the e-mail, its Telegram copy and the chain
rows share one key): when none of them reached the client and none is still on its way, the next channel of the
chain gets the message. Reached: the provider took an e-mail or a Telegram message (e-mail has no delivery
report), or WhatsApp / SMS reported "delivered" - or no report yet within 15 / 30 minutes (plan 3.2). A cancelled
message (visit changed, notifications switched off) stops its chain.

A client may prefer WhatsApp or SMS (`clients.preferred_channel`): when the chain offers that channel, the message
goes there first, then the rest of the chain, and the e-mail last (if the client has one).

It writes to real people at the salon's cost: off until CHANNEL_CHAIN_DELIVERY_ENABLED (Damir) and the salon's own
switch (feature `channel_chain`, the order in its config). The order lives in business_features.
"""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.core.config import settings
from app.api.core.notification_outbox import enqueue_notification
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.business_feature import BusinessFeature
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visit import Visit

FEATURE = "channel_chain"
CHANNELS = ("whatsapp", "sms")
# the visit messages (notification_events); campaigns and the rest keep their own rules
KINDS = ("booking_created", "booking_changed", "booking_cancelled", "booking_reminder")
MARK = ":chain:"
TELEGRAM_SUFFIX = ":tg"
TIMEOUTS = {"whatsapp": timedelta(minutes=15), "sms": timedelta(minutes=30)}
WINDOW = timedelta(days=2)


def _row(db: Session, business_id: int) -> Optional[BusinessFeature]:
    return db.execute(select(BusinessFeature).where(
        BusinessFeature.business_id == business_id, BusinessFeature.key == FEATURE)).scalar_one_or_none()


def setting(db: Session, business_id: int) -> tuple[bool, list[str]]:
    """What the salon chose: switched on, and the order."""
    row = _row(db, business_id)
    channels = (row.config or {}).get("channels") if row else None
    return bool(row and row.enabled), [c for c in channels or [] if c in CHANNELS]


def save(db: Session, business_id: int, enabled: bool, channels: list[str]) -> None:
    row = _row(db, business_id)
    if row is None:
        row = BusinessFeature(business_id=business_id, key=FEATURE, enabled=enabled, config={})
        db.add(row)
    row.enabled = enabled
    # a new dict, so the JSON column sees the change
    row.config = {**(row.config or {}), "channels": list(channels)}
    db.flush()


def available(db: Session, business_id: int) -> list[str]:
    """Chain channels the salon has a verified account for."""
    have = set(db.execute(select(BusinessChannelAccount.channel).where(
        BusinessChannelAccount.business_id == business_id, BusinessChannelAccount.status == "verified",
        BusinessChannelAccount.channel.in_(CHANNELS))).scalars())
    return [c for c in CHANNELS if c in have]


def active(db: Session, business_id: Optional[int]) -> list[str]:
    """The chain that may send now; empty while anything says no."""
    if business_id is None or not settings.channel_chain_delivery_enabled:
        return []
    enabled, channels = setting(db, business_id)
    if not enabled:
        return []
    have = set(available(db, business_id))
    return [c for c in channels if c in have and settings.channel_open(c)]


def is_chain_row(row: NotificationOutbox) -> bool:
    return MARK in (row.event_key or "")


def base_key(event_key: str) -> str:
    return event_key.partition(MARK)[0].removesuffix(TELEGRAM_SUFFIX)


def _phone(client) -> Optional[str]:
    from app.api.core import client_contacts
    return client_contacts.notify_phone(client)


def can_reach(db: Session, business_id: int, client) -> bool:
    return client is not None and bool(_phone(client)) and bool(active(db, business_id))


def start(db: Session, *, business_id: int, visit_id: int, client, kind: str, event_key: str, payload: dict,
          scheduled_at: Optional[datetime] = None) -> bool:
    """No e-mail and no bot chat: the first channel of the chain gets the message."""
    chain = active(db, business_id)
    phone = _phone(client) if client is not None else None
    if kind not in KINDS or not chain or not phone:
        return False
    enqueue_notification(db, business_id=business_id, visit_id=visit_id, event_key=event_key + MARK + chain[0],
                         kind=kind, channel=chain[0], recipient=phone, language=client.language, payload=payload,
                         scheduled_at=scheduled_at)
    return True


def preferred(db: Session, business_id: int, client) -> Optional[str]:
    """The client's own first channel, when the chain may send on it now and there is a phone."""
    choice = getattr(client, "preferred_channel", None) if client is not None else None
    if not choice or not _phone(client):
        return None
    return choice if choice in active(db, business_id) else None


def start_preferred(db: Session, *, business_id: int, visit_id: int, client, kind: str, event_key: str,
                    payload: dict, scheduled_at: Optional[datetime] = None) -> bool:
    """The client prefers a chain channel: it gets the message instead of the e-mail and the bot copy."""
    channel = preferred(db, business_id, client) if kind in KINDS else None
    if channel is None:
        return False
    enqueue_notification(db, business_id=business_id, visit_id=visit_id, event_key=event_key + MARK + channel,
                         kind=kind, channel=channel, recipient=_phone(client), language=client.language,
                         payload=payload, scheduled_at=scheduled_at)
    return True


def _email_last(db: Session, first: NotificationOutbox, group: list[NotificationOutbox], client, base: str,
                now: datetime) -> bool:
    """The chain ran out on a message that started on the client's preferred channel: the e-mail last."""
    from app.api.core import notification_events, notification_preferences
    if any(row.channel in ("email", "telegram") for row in group):
        return False
    email = notification_events._contact_email(client)
    if not email or notification_preferences.enabled_channel(db, first.business_id) != "email":
        return False
    enqueue_notification(db, business_id=first.business_id, visit_id=first.visit_id, event_key=base,
                         kind=first.kind, channel="email", recipient=email, language=first.language,
                         payload=dict(first.payload or {}), scheduled_at=now)
    return True


def _reached(row: NotificationOutbox, now: datetime) -> bool:
    """Reached the client, or may still: nothing to do for this message."""
    if row.status in ("pending", "processing", "captured"):
        return True
    if row.last_error == "gmail_delivery_uncertain":
        # Gmail may have taken it: the worker never resends such a message, and an SMS on top would be a double
        return True
    if row.status != "sent":
        return False
    if row.delivery_status:
        return row.delivery_status == "delivered"
    timeout = TIMEOUTS.get(row.channel)
    return timeout is None or (row.sent_at is not None and row.sent_at > now - timeout)


def advance(db: Session, now: datetime) -> int:
    """Hand each unreached visit message to the next channel of its chain; how many were queued. Caller commits."""
    if not settings.channel_chain_delivery_enabled or not any(settings.channel_open(c) for c in CHANNELS):
        return 0
    business_ids = list(db.execute(select(BusinessFeature.business_id).where(
        BusinessFeature.key == FEATURE, BusinessFeature.enabled.is_(True))).scalars())
    if not business_ids:
        return 0
    rows = db.execute(select(NotificationOutbox).where(
        NotificationOutbox.business_id.in_(business_ids), NotificationOutbox.kind.in_(KINDS),
        NotificationOutbox.channel.in_(("email", "telegram") + CHANNELS),
        NotificationOutbox.created_at >= now - WINDOW,
    ).order_by(NotificationOutbox.id)).scalars().all()
    groups: dict[str, list[NotificationOutbox]] = {}
    for row in rows:
        groups.setdefault(base_key(row.event_key), []).append(row)
    chains: dict[int, list[str]] = {}
    queued = 0
    for base, group in groups.items():
        if any(row.status == "cancelled" for row in group) or any(_reached(row, now) for row in group):
            continue
        first = group[0]
        if first.business_id not in chains:
            chains[first.business_id] = active(db, first.business_id)
        tried = {row.channel for row in group if is_chain_row(row)}
        following = next((c for c in chains[first.business_id] if c not in tried), None)
        visit = db.get(Visit, first.visit_id) if first.visit_id else None
        person = visit.client if visit is not None else None
        phone = _phone(person) if person is not None else None
        if following is None and person is not None and _email_last(db, first, group, person, base, now):
            queued += 1
            continue
        if following is None or not phone:
            continue
        enqueue_notification(db, business_id=first.business_id, visit_id=first.visit_id,
                             event_key=base + MARK + following, kind=first.kind, channel=following, recipient=phone,
                             language=first.language, payload=dict(first.payload or {}), scheduled_at=now)
        queued += 1
    return queued


def run_scheduled() -> int:
    from app.api.core.clock import utcnow
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        queued = advance(db, utcnow())
        db.commit()
        return queued
    finally:
        db.close()
