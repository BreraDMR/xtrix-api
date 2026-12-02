"""Queue booking lifecycle messages inside the visit transaction.

enqueue_notification() only adds a row to the session: the caller commits the visit change
and the notification together, so a rollback never leaves a message about a booking that
does not exist.
"""
from datetime import datetime, time, timedelta, timezone
from typing import Optional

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


def reminder_base_key(event_key: str) -> str:
    return event_key.partition(PUSH_KEY_MARK)[0]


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
        # phone reminders for the same start share the key prefix and stay too
        query = query.filter(
            NotificationOutbox.event_key != keep_key,
            ~NotificationOutbox.event_key.startswith(keep_key + PUSH_KEY_MARK, autoescape=True),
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
) -> None:
    email = _contact_email(client)
    channel = notification_preferences.enabled_channel(db, business.id)
    if not email or channel is None:
        return
    enqueue_notification(
        db,
        business_id=business.id,
        visit_id=visit.id,
        event_key=event_key,
        kind=kind,
        channel=channel,
        recipient=email,
        language=client.language,
        payload=_payload(business, visit, client, source),
        scheduled_at=scheduled_at,
    )


def ensure_reminder(
    db: Session, business: Business, visit: Visit, client: Optional[Client] = None
) -> bool:
    """Create or revive the email and phone reminders for the visit's current start.

    Returns True if anything was queued. The phone reminder does not follow the salon's email
    switch: the visitor turned it on themselves by allowing notifications in the app.
    """
    from app.api.core import notification_push

    email = _ensure_email_reminder(db, business, visit, client or visit.client)
    return notification_push.ensure_reminders(db, business, visit) > 0 or email


def _ensure_email_reminder(db: Session, business: Business, visit: Visit, client: Optional[Client]) -> bool:
    if notification_preferences.enabled_channel(db, business.id) is None:
        cancel_pending_reminders(db, visit.id, channel="email")
        return False
    when = reminder_at(visit, business, notification_preferences.reminder_time(db, business.id))
    if visit.status != "planned" or not _contact_email(client) or when is None or when <= utcnow():
        cancel_pending_reminders(db, visit.id, channel="email")
        return False
    key = reminder_event_key(visit)
    existing = db.query(NotificationOutbox).filter(NotificationOutbox.event_key == key).first()
    if existing:
        # a visit moved back to an earlier time gets its cancelled reminder back
        if existing.status == "cancelled":
            existing.status = "pending"
            existing.scheduled_at = when
            existing.attempts = 0
            existing.last_error = None
            existing.updated_at = utcnow()
            return True
        return False
    _queue(db, business, visit, client, KIND_REMINDER, key, scheduled_at=when)
    return True


def queue_booking_created(
    db: Session, business: Business, visit: Visit, client: Optional[Client] = None,
    *, source: Optional[str] = None,
) -> None:
    client = client or visit.client
    _queue(db, business, visit, client, KIND_CREATED, f"visit:{visit.id}:created", source=source)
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
