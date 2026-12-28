"""How many messages of each kind the salon's last 30 days would have sent (XT-1228).

Counted from the visits themselves, not from the outbox: the owner wants to know what a route would cost before
choosing it. `unreachable` are the ones to clients with neither an e-mail nor a chat with the salon's bot - what
"SMS when it did not reach" would spend for sure. A fixed number of queries whatever the salon's size.
"""
from collections import Counter
from datetime import datetime, timedelta
from typing import Iterable, NamedTuple, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.core import message_routes, notification_events, notification_preferences, salon_telegram
from app.api.core.clock import utcnow
from app.db.models.business import Business
from app.db.models.business_audit_event import BusinessAuditEvent
from app.db.models.client import Client
from app.db.models.client_contact import ClientContact
from app.db.models.client_telegram_link import ClientTelegramLink
from app.db.models.visit import Visit
from app.db.models.visit_event import VisitEvent
from app.db.models.waitlist import WaitlistOffer

PERIOD = timedelta(days=30)


class Count(NamedTuple):
    messages: int = 0
    unreachable: int = 0


def _unreachable(db: Session, business_id: int, client_ids: set[int]) -> set[int]:
    """The same answer as client_contacts.notify_email and the bot link give one by one."""
    if not client_ids:
        return set()
    column = {cid: bool((email or "").strip()) for cid, email in db.execute(
        select(Client.id, Client.contact_email).where(Client.id.in_(client_ids)))}
    allowed: dict[int, bool] = {}
    for cid, notify in db.execute(select(ClientContact.client_id, ClientContact.notify).where(
            ClientContact.client_id.in_(client_ids), ClientContact.kind == "email")):
        allowed[cid] = allowed.get(cid, False) or notify
    # cards without contact rows fall back to the old column
    reached = {cid for cid in client_ids if allowed.get(cid, column.get(cid, False))}
    if salon_telegram.working_bot(db, business_id) is not None:
        reached |= set(db.execute(select(ClientTelegramLink.client_id).where(
            ClientTelegramLink.business_id == business_id, ClientTelegramLink.client_id.in_(client_ids))).scalars())
    return client_ids - reached


def last_month(db: Session, business: Business, now: Optional[datetime] = None) -> dict[str, Count]:
    now = now or utcnow()
    since = now - PERIOD
    settings_row = notification_preferences.get_settings(db, business.id)
    crm = settings_row is None or settings_row.crm_visit_messages_enabled
    offsets = notification_preferences.reminder_offsets(db, business.id)
    at_time = notification_preferences.reminder_time(db, business.id)
    clients: dict[str, list[int]] = {kind: [] for kind in message_routes.VISIT_KINDS}

    visits = db.execute(select(Visit.client_id, Visit.date_start, Visit.created_at, Visit.status, Visit.source).where(
        Visit.business_id == business.id, Visit.deleted_at.is_(None), Visit.client_id.is_not(None),
        (Visit.created_at >= since) | Visit.date_start.between(since, now))).all()
    for visit in visits:
        made = visit.created_at or since
        if made >= since and visit.date_start > made and (visit.source == "online" or (crm and visit.source != "import")):
            clients["booking_created"].append(visit.client_id)
        if since <= visit.date_start <= now and visit.status != "cancelled":
            due = ([visit.date_start - timedelta(hours=hours) for hours in offsets]
                   or [notification_events.reminder_at(visit, business, at_time)])
            clients["booking_reminder"] += [visit.client_id] * sum(when > made for when in due)

    for kind, event in (("booking_changed", "rescheduled"), ("booking_cancelled", "cancelled")):
        clients[kind] += db.execute(select(Visit.client_id).join(VisitEvent, VisitEvent.visit_id == Visit.id).where(
            VisitEvent.business_id == business.id, VisitEvent.event_type == event, VisitEvent.created_at >= since,
            Visit.client_id.is_not(None))).scalars().all()
    if crm:
        # what the staff moved and cancelled is in the salon's journal; past visits are never announced
        for action, changes, client_id in db.execute(
                select(BusinessAuditEvent.action, BusinessAuditEvent.changes, Visit.client_id)
                .join(Visit, Visit.id == BusinessAuditEvent.entity_id).where(
                    BusinessAuditEvent.business_id == business.id, BusinessAuditEvent.entity_type == "visit",
                    BusinessAuditEvent.action.in_(("visit.moved", "visit.cancelled")),
                    BusinessAuditEvent.created_at >= since, Visit.date_start > BusinessAuditEvent.created_at,
                    Visit.client_id.is_not(None))):
            if action == "visit.cancelled":
                clients["booking_cancelled"].append(client_id)
            elif "date_start" in (changes or {}):
                clients["booking_changed"].append(client_id)

    lost = _unreachable(db, business.id, {cid for ids in clients.values() for cid in ids})
    result = {kind: _count(ids, lost) for kind, ids in clients.items()}
    # an offer always has the address the person joined with
    result[message_routes.WAITLIST_KIND] = Count(messages=db.query(WaitlistOffer.id).filter(
        WaitlistOffer.business_id == business.id, WaitlistOffer.created_at >= since).count())
    return result


def _count(client_ids: Iterable[int], lost: set[int]) -> Count:
    per_client = Counter(client_ids)
    return Count(sum(per_client.values()), sum(n for cid, n in per_client.items() if cid in lost))
