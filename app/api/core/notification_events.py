"""Queue booking lifecycle messages inside the visit transaction.

enqueue_notification() only adds a row to the session: the caller commits the visit change
and the notification together, so a rollback never leaves a message about a booking that
does not exist.
"""
from datetime import datetime, time, timedelta, timezone
from typing import Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.core import notification_preferences
from app.api.core.availability import salon_zone
from app.api.core.clock import utcnow
from app.api.core.notification_outbox import enqueue_notification
from app.db.models.business import Business
from app.db.models.client import Client
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visit import Visit

KIND_CREATED = "booking_created"
KIND_CHANGED = "booking_changed"
KIND_CANCELLED = "booking_cancelled"
KIND_REMINDER = "booking_reminder"
# a phone reminder's key is the visit reminder key plus this mark and the device id
PUSH_KEY_MARK = ":push:"
# the copy of a visit message for the client's chat with the salon's bot (C2): the email key plus this
TELEGRAM_KEY_SUFFIX = ":tg"
# C4: a visit message handed on to the salon's WhatsApp / SMS - the message key plus this and the channel
CHAIN_KEY_MARK = ":chain:"
# messages about changes the staff made in the CRM carry this source and their own salon switch
SOURCE_CRM = "crm"
CRM_SWITCH = "crm_visit_messages_enabled"


def reminder_event_key(visit: Visit) -> str:
    return f"visit:{visit.id}:reminder:{visit.date_start.isoformat()}"


def reminder_at(
    visit: Visit, business: Business, at_time: str = notification_preferences.DEFAULT_REMINDER_TIME
) -> Optional[datetime]:
    """The business's local reminder time on the day before the visit, as UTC."""
    if not visit.date_start:
        return None
    zone = salon_zone(business.timezone)
    local_start = visit.date_start.replace(tzinfo=timezone.utc).astimezone(zone)
    hour, minute = (int(part) for part in at_time.split(":"))
    local_reminder = datetime.combine(
        local_start.date() - timedelta(days=1), time(hour, minute), tzinfo=zone
    )
    return local_reminder.astimezone(timezone.utc).replace(tzinfo=None)


# R18: a reminder N hours before the visit is the visit reminder key plus this mark and N
OFFSET_KEY_MARK = ":h"


def reminder_base_key(event_key: str) -> str:
    return (event_key.partition(PUSH_KEY_MARK)[0].partition(CHAIN_KEY_MARK)[0].removesuffix(TELEGRAM_KEY_SUFFIX)
            .partition(OFFSET_KEY_MARK)[0])


def reminder_slots(db: Session, business: Business, visit: Visit) -> list[tuple[str, Optional[datetime]]]:
    """(event key, UTC time) of each email reminder of the visit: N hours before, or the day before."""
    key = reminder_event_key(visit)
    offsets = notification_preferences.reminder_offsets(db, business.id)
    if not offsets or not visit.date_start:
        return [(key, reminder_at(visit, business, notification_preferences.reminder_time(db, business.id)))]
    return [(f"{key}{OFFSET_KEY_MARK}{hours}", visit.date_start - timedelta(hours=hours)) for hours in offsets]


def first_reminder_at(db: Session, business: Business, visit: Visit) -> Optional[datetime]:
    """The earliest reminder - the one the phone gets too."""
    times = [when for _key, when in reminder_slots(db, business, visit) if when is not None]
    return min(times) if times else None


def reminder_still_due(db: Session, row: NotificationOutbox) -> bool:
    """The visit is still planned at the time this reminder was written for."""
    # a plain read on purpose: holding a visit lock through the SMTP call would stall the calendar
    visit = db.query(Visit).filter(Visit.id == row.visit_id).populate_existing().first() if row.visit_id else None
    return bool(
        visit is not None
        and visit.status == "planned"
        and visit.deleted_at is None
        and visit.archived_at is None
        and reminder_event_key(visit) == reminder_base_key(row.event_key)
    )


def _naive_utc(value) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
    if parsed is not None and parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def retry_outdated(row: NotificationOutbox, visit: Optional[Visit], now: Optional[datetime] = None) -> bool:
    """A manual retry of this visit message would tell the client what is no longer true.

    "Booked" or "moved" with an old time, a reminder for a visit that has begun or moved, a
    cancellation of a visit that is planned again. Other messages are never outdated here.
    """
    if row.visit_id is None or row.kind not in (KIND_CREATED, KIND_CHANGED, KIND_REMINDER, KIND_CANCELLED):
        return False
    if row.kind == KIND_CANCELLED:
        # a deleted visit is still a cancelled one for the client
        return visit is not None and visit.deleted_at is None and visit.status != "cancelled"
    if visit is None or visit.deleted_at is not None or visit.archived_at is not None:
        return True
    if visit.status != "planned" or visit.date_start <= (now or utcnow()):
        return True
    if row.kind == KIND_REMINDER:
        return reminder_event_key(visit) != reminder_base_key(row.event_key)
    return _naive_utc((row.payload or {}).get("start")) != visit.date_start


def cancel_pending_reminders(
    db: Session, visit_id: int, keep_key: Optional[str] = None, channel: Optional[str] = None
) -> int:
    query = db.query(NotificationOutbox).filter(
        NotificationOutbox.visit_id == visit_id,
        NotificationOutbox.kind == KIND_REMINDER,
        NotificationOutbox.status == "pending",
    )
    if channel:
        query = query.filter(NotificationOutbox.channel == channel)
    if keep_key:
        # phone reminders and the Telegram copy for the same start share the key prefix and stay too
        query = query.filter(
            NotificationOutbox.event_key != keep_key,
            NotificationOutbox.event_key != keep_key + TELEGRAM_KEY_SUFFIX,
            ~NotificationOutbox.event_key.startswith(keep_key + PUSH_KEY_MARK, autoescape=True),
            ~NotificationOutbox.event_key.startswith(keep_key + OFFSET_KEY_MARK, autoescape=True),
            ~NotificationOutbox.event_key.startswith(keep_key + CHAIN_KEY_MARK, autoescape=True),
        )
    return query.update(
        {NotificationOutbox.status: "cancelled", NotificationOutbox.updated_at: utcnow()},
        synchronize_session=False,
    )



def _contact_email(client: Optional[Client]) -> Optional[str]:
    # the primary email, or the first one the client lets us write to
    from app.api.core import client_contacts

    return client_contacts.notify_email(client)


def _payload(business: Business, visit: Visit, client: Client, source: Optional[str] = None) -> dict:
    extra = {"source": source} if source else {}
    return {
        **extra,
        "business_name": business.name,
        "business_timezone": business.timezone,
        "client_name": client.full_name,
        "service_name": visit.service_name or "",
        "start": visit.date_start.isoformat() if visit.date_start else None,
        "visit_id": visit.id,
    }


def _queue(
    db: Session,
    business: Business,
    visit: Visit,
    client: Optional[Client],
    kind: str,
    event_key: str,
    scheduled_at: Optional[datetime] = None,
    source: Optional[str] = None,
    guest: Optional[tuple[str, str]] = None,
) -> None:
    channel = notification_preferences.enabled_channel(db, business.id)
    if client is None or channel is None:
        return
    from app.api.core import channel_chain, message_routes
    if message_routes.is_off(db, business.id, kind):
        return
    email = _contact_email(client)
    chat_id = _telegram_chat(db, business.id, client)
    payload = _payload(business, visit, client, source)
    # C4, XT-1228: SMS or WhatsApp when the route or the client puts it first, or there is no other way
    first = channel_chain.first_channel(db, business.id, client, kind,
                                        has_free=bool(email or guest) or chat_id is not None)
    if first is not None:
        if not email and guest:
            # kept for the letter that follows if this one does not get there
            payload = {**payload, "guest_name": guest[0], "guest_email": guest[1]}
        channel_chain.start(db, business_id=business.id, visit_id=visit.id, client=client, kind=kind,
                            event_key=event_key, payload=payload, channel=first, scheduled_at=scheduled_at)
        return
    if not email and guest:
        # booked with a phone the salon knows, on a card without an address: this one letter goes where the guest
        # asked, under the name they typed - the card's own name is not theirs to learn
        email, payload = guest[1], {**payload, "client_name": guest[0]}
    if email:
        enqueue_notification(
            db,
            business_id=business.id,
            visit_id=visit.id,
            event_key=event_key,
            kind=kind,
            channel=channel,
            recipient=email,
            language=client.language,
            payload=payload,
            scheduled_at=scheduled_at,
        )
    if chat_id is not None:
        # the client opened the salon's bot themselves: the same message goes there too
        enqueue_notification(
            db,
            business_id=business.id,
            visit_id=visit.id,
            event_key=event_key + TELEGRAM_KEY_SUFFIX,
            kind=kind,
            channel="telegram",
            recipient=str(chat_id),
            language=client.language,
            payload=_payload(business, visit, client, source),
            scheduled_at=scheduled_at,
        )


def _telegram_chat(db: Session, business_id: int, client: Optional[Client]) -> Optional[int]:
    from app.api.core import salon_telegram

    if client is None or salon_telegram.working_bot(db, business_id) is None:
        return None
    return salon_telegram.chat_of(db, business_id, client.id)


def _reachable(db: Session, business_id: int, client: Optional[Client]) -> bool:
    if _contact_email(client) or _telegram_chat(db, business_id, client) is not None:
        return True
    from app.api.core import channel_chain
    return channel_chain.can_reach(db, business_id, client, KIND_REMINDER)


def ensure_reminder(
    db: Session, business: Business, visit: Visit, client: Optional[Client] = None, now: Optional[datetime] = None
) -> bool:
    """Create or revive the email and phone reminders for the visit's current start.

    Returns True if anything was queued. The phone reminder does not follow the salon's email
    switch: the visitor turned it on themselves by allowing notifications in the app.
    """
    from app.api.core import notification_push

    email = _ensure_email_reminder(db, business, visit, client or visit.client, now or utcnow())
    return notification_push.ensure_reminders(db, business, visit) > 0 or email


def on_its_way(now: datetime):
    """A pending row that is due, being retried or handed on from another channel - not one waiting for its day."""
    return or_(NotificationOutbox.attempts > 0, NotificationOutbox.scheduled_at <= now)


def _ensure_email_reminder(db: Session, business: Business, visit: Visit, client: Optional[Client],
                           now: datetime) -> bool:
    if notification_preferences.enabled_channel(db, business.id) is None:
        cancel_pending_reminders(db, visit.id, channel="email")
        return False
    every = [(key, when) for key, when in reminder_slots(db, business, visit) if when is not None]
    slots = [(key, when) for key, when in every if when > now]
    from app.api.core import channel_chain, message_routes
    route = message_routes.route_of(db, business.id, KIND_REMINDER)
    if route == message_routes.OFF or visit.status != "planned" or not _reachable(db, business.id, client):
        for channel in ("email", "telegram", "whatsapp", "sms"):
            cancel_pending_reminders(db, visit.id, channel=channel)
        return False
    CHAIN_CHANNELS = channel_chain.CHANNELS

    def keys_of(some) -> set[str]:
        return ({key for key, _when in some} | {key + TELEGRAM_KEY_SUFFIX for key, _when in some}
                | {key + CHAIN_KEY_MARK + channel for key, _when in some for channel in CHAIN_CHANNELS})

    # R18: reminders of another setting (offsets changed or switched off) do not go out
    db.query(NotificationOutbox).filter(
        NotificationOutbox.visit_id == visit.id, NotificationOutbox.kind == KIND_REMINDER,
        NotificationOutbox.status == "pending",
        NotificationOutbox.channel.in_(("email", "telegram") + CHAIN_CHANNELS),
        NotificationOutbox.event_key.notin_(keys_of(slots)),
        # a reminder whose time has come may still be retried or sent by SMS after a failed e-mail
        ~(NotificationOutbox.event_key.in_(keys_of(every)) & on_its_way(now)),
    ).update({NotificationOutbox.status: "cancelled", NotificationOutbox.updated_at: now},
             synchronize_session=False)
    changed = False
    first = channel_chain.first_channel(
        db, business.id, client, KIND_REMINDER,
        has_free=bool(_contact_email(client)) or _telegram_chat(db, business.id, client) is not None)
    for key, when in slots:
        existing = db.query(NotificationOutbox).filter(
            NotificationOutbox.event_key.in_((key, key + TELEGRAM_KEY_SUFFIX)
                                             + tuple(key + CHAIN_KEY_MARK + channel for channel in CHAIN_CHANNELS))).all()
        if route != message_routes.LEGACY:
            # XT-1228: the route may start on another channel than when this reminder was queued
            existing = channel_chain.realign(existing, first, now)
        if existing:
            # a visit moved back to an earlier time gets its cancelled reminders back
            for row in existing:
                if row.status == "cancelled":
                    row.status = "pending"
                    row.scheduled_at = when
                    row.attempts = 0
                    row.last_error = None
                    row.updated_at = now
                    changed = True
            continue
        _queue(db, business, visit, client, KIND_REMINDER, key, scheduled_at=when)
        changed = True
    return changed


def queue_booking_created(
    db: Session, business: Business, visit: Visit, client: Optional[Client] = None,
    *, source: Optional[str] = None, guest: Optional[tuple[str, str]] = None,
) -> None:
    client = client or visit.client
    _queue(db, business, visit, client, KIND_CREATED, f"visit:{visit.id}:created", source=source, guest=guest)
    ensure_reminder(db, business, visit, client)


def queue_booking_changed(
    db: Session, business: Business, visit: Visit, client: Optional[Client] = None,
    *, source: Optional[str] = None,
) -> None:
    client = client or visit.client
    cancel_pending_reminders(db, visit.id)
    # the timestamp keeps two separate moves to the same time from sharing one message
    key = f"visit:{visit.id}:changed:{visit.date_start.isoformat()}:{utcnow().isoformat()}"
    _queue(db, business, visit, client, KIND_CHANGED, key, source=source)
    ensure_reminder(db, business, visit, client)


def queue_booking_cancelled(
    db: Session, business: Business, visit: Visit, client: Optional[Client] = None,
    *, event_key: Optional[str] = None, source: Optional[str] = None,
) -> None:
    client = client or visit.client
    cancel_pending_reminders(db, visit.id)
    _queue(db, business, visit, client, KIND_CANCELLED, event_key or f"visit:{visit.id}:cancelled", source=source)


def crm_messages_on(db: Session, business_id: Optional[int]) -> bool:
    return notification_preferences.message_channel(db, business_id, CRM_SWITCH) is not None


def queue_crm_visit_saved(
    db: Session,
    visit: Visit,
    *,
    created: bool = False,
    previous_status: Optional[str] = None,
    previous_start: Optional[datetime] = None,
) -> None:
    """Tell the client about a visit the staff created, moved or cancelled in the CRM.

    Called inside the visit's transaction, before the commit. Only real transitions count,
    so saving the same form twice doesn't queue a second message, and anything in the past
    is never announced - that's usually staff filling in history.
    """
    if not visit.business_id or not crm_messages_on(db, visit.business_id):
        return
    business = db.get(Business, visit.business_id)
    if business is None or business.deleted_at is not None:
        return
    now = utcnow()
    planned_ahead = visit.status == "planned" and visit.date_start is not None and visit.date_start > now
    if created:
        if planned_ahead:
            queue_booking_created(db, business, visit, source=SOURCE_CRM)
        return
    if previous_status != "cancelled" and visit.status == "cancelled":
        if previous_start is not None and previous_start > now:
            # the stamp lets a visit that was restored and cancelled again say so again
            key = f"visit:{visit.id}:crm-cancelled:{now.isoformat()}"
            queue_booking_cancelled(db, business, visit, event_key=key, source=SOURCE_CRM)
        return
    if previous_status == "planned" and planned_ahead and previous_start != visit.date_start:
        queue_booking_changed(db, business, visit, source=SOURCE_CRM)
