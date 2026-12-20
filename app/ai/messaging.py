"""send_message for the assistant (E1): who can be reached, how, and the sending itself.

Messages are the owner's, like campaigns and the inbox (`notification_business_id`): staff are refused.
A named client is reached in an open chat with the salon's bot (Telegram), otherwise by email through
the outbox (`salon_message`, from the salon's own sender where it has one). A segment is an ordinary
email campaign - marketing consent, the campaign's limits and its frozen audience apply as on the screen.
"""
import uuid
from typing import Optional

from sqlalchemy.orm import Session

from app.api.core import campaign_service, client_contacts, features, inbox
from app.api.core.notification_access import notification_business_id
from app.api.core.notification_outbox import enqueue_notification
from app.api.core.permissions import get_staff_record, get_user_business_id
from app.db.models.business import Business
from app.db.models.campaign import Campaign
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.conversation import Conversation
from app.db.models.user import User

KIND = "salon_message"


def may_send(db: Session, user: User) -> bool:
    allowed = user.role == "admin" or (user.role in ("business_owner", "specialist") and not get_staff_record(db, user))
    return bool(allowed and get_user_business_id(user, db))


def _client(db: Session, business_id: int, client_id: int) -> Optional[Client]:
    return (db.query(Client).join(ClientBusinessRelation, ClientBusinessRelation.client_id == Client.id)
            .filter(Client.id == client_id, Client.deleted_at.is_(None),
                    ClientBusinessRelation.business_id == business_id).first())


def _chat(db: Session, business_id: int, client_id: int) -> Optional[Conversation]:
    return (db.query(Conversation).filter(Conversation.business_id == business_id, Conversation.client_id == client_id,
                                          Conversation.channel == "telegram")
            .order_by(Conversation.last_message_at.desc()).first())


def _pick(db: Session, business_id: int, client: Client, requested: str) -> Optional[str]:
    if requested in ("auto", "telegram") and _chat(db, business_id, client.id) is not None:
        return "telegram"
    if requested in ("auto", "email") and client_contacts.notify_email(client):
        return "email"
    return None


def client_channel(db: Session, user: User, client_id: Optional[int], requested: str) -> Optional[str]:
    """For the preview: the channel the run would use, or None."""
    business_id = get_user_business_id(user, db)
    client = _client(db, business_id, client_id) if business_id and client_id else None
    return _pick(db, business_id, client, requested) if client is not None else None


def send_to_client(db: Session, user: User, locale: str, client_id: int, requested: str,
                   subject: Optional[str], text: str) -> dict:
    from app.ai.executor import ActionFailed
    business_id = notification_business_id(db, user, locale)
    client = _client(db, business_id, client_id)
    if client is None:
        raise ActionFailed(404, "client_not_found")
    channel = _pick(db, business_id, client, requested)
    if channel is None:
        raise ActionFailed(409, "message_channel_unavailable")
    if channel == "telegram":
        inbox.reply(db, _chat(db, business_id, client.id), user, text)
    else:
        business = db.get(Business, business_id)
        enqueue_notification(db, event_key=f"{KIND}:{uuid.uuid4().hex}", kind=KIND,
                             recipient=client_contacts.notify_email(client), business_id=business_id,
                             user_id=user.id, language=client.language,
                             payload={"subject": subject, "text": text,
                                      "business_name": business.name if business else None})
    db.commit()
    return {"channel": channel, "recipients": 1, "client_id": client.id}


def _segment_campaign(business_id: int, user_id: int, segment: str, subject: Optional[str], text: str) -> Campaign:
    return Campaign(business_id=business_id, name=f"Assistant: {segment}", subject=subject or text[:60],
                    body=text, segment_kind="client_filters", audience_filters={"segment": segment},
                    inactive_days=90, created_by=user_id)


def segment_reach(db: Session, user: User, segment: str) -> Optional[tuple[int, int]]:
    """For the preview: (who gets it, who is left out without consent or email); None if not allowed."""
    if not may_send(db, user):
        return None
    business_id = get_user_business_id(user, db)
    probe = _segment_campaign(business_id, user.id, segment, None, "-")
    in_segment = campaign_service.segment_client_ids(db, probe) or set()
    recipients = campaign_service.campaign_recipients(db, probe)
    return len(recipients), max(len(in_segment) - len(recipients), 0)


def send_to_segment(db: Session, user: User, locale: str, segment: str, subject: Optional[str], text: str) -> dict:
    from app.ai.executor import ActionFailed
    business_id = notification_business_id(db, user, locale)
    features.ensure_enabled(db, business_id, "campaigns", locale)
    campaign = _segment_campaign(business_id, user.id, segment, subject, text)
    db.add(campaign)
    db.flush()
    preview = campaign_service.preview_campaign(db, campaign, locale)
    if not preview["recipient_count"]:
        raise ActionFailed(409, "nobody_to_send")
    campaign_service.confirm_campaign(db, campaign, user, locale,
                                      seen=(preview["audience_hash"], preview["content_hash"]))
    campaign_service.dispatch_campaign(db, campaign, locale)
    db.commit()
    return {"channel": "email", "recipients": campaign.recipient_count, "excluded": preview["excluded_count"],
            "campaign_id": campaign.id}
