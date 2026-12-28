"""The channel chain for visit messages (C4, decision 23.12) and how a message route moves between channels (XT-1228).

Which channels a message may use is the route of its kind (message_routes). SMS and WhatsApp leave through the
salon's own verified accounts; without one, SMS go through the platform's while the salon has prepaid parts
(sms_balance). A client with neither an e-mail nor a chat with the salon's bot gets the message on
the paid channel right away, and so does everyone when the route puts it first. Otherwise every round looks at the
visit messages that ran into trouble in the last two days, grouped by the message (the e-mail, its Telegram copy
and the chain rows share one key): when none of them reached the client and none is still on its way, the next
channel gets the message, and after the paid ones the free ones. Reached: the provider took an e-mail or a Telegram
message (e-mail has no delivery report), or WhatsApp / SMS reported "delivered" - or no report yet within 15 / 30
minutes (plan 3.2). A cancelled message (visit changed, notifications switched off) stops its chain.

A client may prefer WhatsApp or SMS (`clients.preferred_channel`): when the route offers that channel, the message
goes there first, then the rest of the chain, and the e-mail last (if the client has one).

It writes to real people for money: the paid channels are off until CHANNEL_CHAIN_DELIVERY_ENABLED. The
older chain - one order for all visit messages, feature `channel_chain` - still works for salons that switched it
on and picked no route; there a message keeps moving exactly as it did.
"""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.core import message_routes, sms_balance
from app.api.core.config import settings
from app.api.core.notification_outbox import enqueue_notification
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.business_feature import BusinessFeature
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visit import Visit

FEATURE = "channel_chain"
CHANNELS = ("whatsapp", "sms")
# the visit messages (notification_events); campaigns and the rest keep their own rules
KINDS = message_routes.VISIT_KINDS
MARK = ":chain:"
TELEGRAM_SUFFIX = ":tg"
TIMEOUTS = {"whatsapp": timedelta(minutes=15), "sms": timedelta(minutes=30)}
WINDOW = timedelta(days=2)
# a waiting row put aside because the route starts elsewhere now; unlike a cancelled one it doesn't end the message
REROUTED = "route_changed"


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
    """Paid channels the salon can use: its own verified account, or for SMS the platform's while parts are left."""
    have = set(db.execute(select(BusinessChannelAccount.channel).where(
        BusinessChannelAccount.business_id == business_id, BusinessChannelAccount.status == "verified",
        BusinessChannelAccount.channel.in_(CHANNELS))).scalars())
    if "sms" not in have and sms_balance.platform_ready() and sms_balance.parts_left(db, business_id) > 0:
        have.add("sms")
    return [c for c in CHANNELS if c in have]


def active(db: Session, business_id: Optional[int], kind: str) -> list[str]:
    """The paid channels this kind of message may use now; empty while anything says no."""
    if business_id is None or not settings.channel_chain_delivery_enabled:
        return []
    chosen = message_routes.choices(db, business_id)
    route = chosen.route(kind)
    if route == message_routes.LEGACY:
        channels = list(chosen.chain)
    else:
        channels = [message_routes.CHANNEL[route]] if route in message_routes.CHANNEL else []
    if not channels:
        return []
    have = set(available(db, business_id))
    return [c for c in channels if c in have and message_routes.delivery_open(c)]


def is_chain_row(row: NotificationOutbox) -> bool:
    return MARK in (row.event_key or "")


def base_key(event_key: str) -> str:
    return event_key.partition(MARK)[0].removesuffix(TELEGRAM_SUFFIX)


def _phone(client) -> Optional[str]:
    from app.api.core import client_contacts
    return client_contacts.notify_phone(client)


def can_reach(db: Session, business_id: int, client, kind: str) -> bool:
    return client is not None and bool(_phone(client)) and bool(active(db, business_id, kind))


def first_channel(db: Session, business_id: int, client, kind: str, *, has_free: bool) -> Optional[str]:
    """The paid channel this message starts on; None - it starts on the free ones (or has nowhere to go)."""
    if client is None or not _phone(client):
        return None
    channels = active(db, business_id, kind)
    if not channels:
        return None
    preferred = getattr(client, "preferred_channel", None)
    if preferred in channels:
        return preferred
    if not has_free or message_routes.route_of(db, business_id, kind) in message_routes.PAID_FIRST:
        return channels[0]
    return None


def start(db: Session, *, business_id: int, visit_id: int, client, kind: str, event_key: str, payload: dict,
          channel: str, scheduled_at: Optional[datetime] = None) -> None:
    enqueue_notification(db, business_id=business_id, visit_id=visit_id, event_key=event_key + MARK + channel,
                         kind=kind, channel=channel, recipient=_phone(client), language=client.language,
                         payload=payload, scheduled_at=scheduled_at)


def gate(db: Session, row: NotificationOutbox) -> Optional[tuple[str, str]]:
    """Why a queued chain row must not leave now: (its final status, the reason). None - send it.

    A skipped row hands the message on to the free channels; a cancelled one ends it.
    """
    route = message_routes.route_of(db, row.business_id, row.kind)
    if route == message_routes.LEGACY:
        return None if row.channel in active(db, row.business_id, row.kind) else ("cancelled", "notifications_disabled")
    if message_routes.CHANNEL.get(route) != row.channel:
        return "skipped", "channel_route_changed"
    if not message_routes.delivery_open(row.channel):
        return "skipped", f"{row.channel}_delivery_off"
    return None


def _put(db: Session, group: list[NotificationOutbox], now: datetime, *, event_key: str, **values) -> None:
    """Queue the message on one more channel, or bring back the copy that was put aside there."""
    parked = next((row for row in group if row.event_key == event_key and row.last_error == REROUTED), None)
    if parked is None:
        enqueue_notification(db, event_key=event_key, scheduled_at=now, **values)
        return
    parked.status, parked.scheduled_at, parked.attempts, parked.last_error = "pending", now, 0, None
    parked.updated_at = now


def _free_last(db: Session, first: NotificationOutbox, group: list[NotificationOutbox], client, base: str,
               now: datetime, *, legacy: bool) -> bool:
    """The paid channels ran out on a message that started on one of them: the free ones last.

    The older chain knew the e-mail only, so its salons keep getting just that.
    """
    from app.api.core import notification_events, notification_preferences
    if any(row.channel in ("email", "telegram") for row in group if row.last_error != REROUTED):
        return False
    if notification_preferences.enabled_channel(db, first.business_id) != "email":
        return False
    payload = dict(first.payload or {})
    email = notification_events._contact_email(client)
    if not email and payload.get("guest_email"):
        # booked on a card without an address: the letter goes where the guest asked, under the name they typed
        email, payload = payload["guest_email"], {**payload, "client_name": payload.get("guest_name") or ""}
    chat_id = None if legacy else notification_events._telegram_chat(db, first.business_id, client)
    common = dict(business_id=first.business_id, visit_id=first.visit_id, kind=first.kind, language=first.language)
    if email:
        _put(db, group, now, event_key=base, channel="email", recipient=email, payload=payload, **common)
    if chat_id is not None:
        _put(db, group, now, event_key=base + TELEGRAM_SUFFIX, channel="telegram", recipient=str(chat_id),
             payload=dict(first.payload or {}), **common)
    return bool(email) or chat_id is not None


def realign(rows: list[NotificationOutbox], first: Optional[str], now: datetime) -> list[NotificationOutbox]:
    """Rows of one waiting reminder that match where its route starts now; the others are put aside.

    A reminder that already left somewhere is not touched: from there it only moves on.
    """
    if any(row.status not in ("pending", "cancelled") for row in rows):
        return [row for row in rows if row.last_error != REROUTED]
    fitting = []
    for row in rows:
        if (row.channel == first) if first else not is_chain_row(row):
            fitting.append(row)
        else:
            row.status, row.last_error, row.updated_at = "cancelled", REROUTED, now
    return fitting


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


def _troubled(db: Session, now: datetime) -> dict[str, list[NotificationOutbox]]:
    """Visit messages with a row that failed or may have got lost lately: {message key: all its rows}."""
    since = now - WINDOW
    # a reminder is queued weeks ahead, so its due time counts as well as the day it was queued
    ids = db.execute(select(NotificationOutbox.id, NotificationOutbox.visit_id).where(
        NotificationOutbox.visit_id.is_not(None), NotificationOutbox.kind.in_(KINDS),
        NotificationOutbox.channel.in_(("email", "telegram") + CHANNELS),
        or_(NotificationOutbox.created_at >= since, NotificationOutbox.scheduled_at >= since),
        or_(NotificationOutbox.status.in_(("failed", "skipped")),
            (NotificationOutbox.status == "sent") & or_(NotificationOutbox.delivery_status == "undelivered",
                                                        NotificationOutbox.channel.in_(CHANNELS))),
    )).all()
    if not ids:
        return {}
    lately = {row_id for row_id, _visit_id in ids}
    groups: dict[str, list[NotificationOutbox]] = {}
    for row in db.execute(select(NotificationOutbox).where(
            NotificationOutbox.visit_id.in_({visit_id for _row_id, visit_id in ids}), NotificationOutbox.kind.in_(KINDS),
            NotificationOutbox.channel.in_(("email", "telegram") + CHANNELS)).order_by(NotificationOutbox.id)).scalars():
        groups.setdefault(base_key(row.event_key), []).append(row)
    return {base: group for base, group in groups.items() if any(row.id in lately for row in group)}


def advance(db: Session, now: datetime) -> int:
    """Hand each unreached visit message to the next channel of its route; how many were queued. Caller commits."""
    from app.api.core import notification_events
    paid_open = any(message_routes.delivery_open(channel) for channel in CHANNELS)
    plans: dict[tuple[int, str], tuple[str, list[str]]] = {}
    queued = 0
    for base, group in _troubled(db, now).items():
        live = [row for row in group if row.last_error != REROUTED]
        if (not live or any(row.status == "cancelled" for row in live) or any(_reached(row, now) for row in live)):
            continue
        first = live[0]
        plan = (first.business_id, first.kind)
        if plan not in plans:
            plans[plan] = (message_routes.route_of(db, *plan), active(db, *plan))
        route, channels = plans[plan]
        legacy = route == message_routes.LEGACY
        if route == message_routes.OFF or (legacy and not paid_open):
            continue
        tried = {row.channel for row in live if is_chain_row(row)}
        following = next((c for c in channels if c not in tried), None)
        if following is None and not tried:
            continue  # only the free channels, and they have had their turn
        visit = db.get(Visit, first.visit_id)
        person = visit.client if visit is not None else None
        if person is None or (not legacy and notification_events.retry_outdated(first, visit, now)):
            continue
        if following is None:
            queued += _free_last(db, first, group, person, base, now, legacy=legacy)
            continue
        phone = _phone(person)
        if not phone:
            continue
        _put(db, group, now, event_key=base + MARK + following, business_id=first.business_id,
             visit_id=first.visit_id, kind=first.kind, channel=following, recipient=phone,
             language=first.language, payload=dict(first.payload or {}))
        queued += 1
    return queued


def run_scheduled() -> int:
    from app.api.core import waitlist_service
    from app.api.core.clock import utcnow
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        queued = advance(db, utcnow()) + waitlist_service.email_unreached_offers(db, utcnow())
        db.commit()
        return queued
    finally:
        db.close()
