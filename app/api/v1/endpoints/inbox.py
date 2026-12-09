"""The salon's inbox (C5): conversations with clients and leads, owner-level like the notifications."""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import inbox, salon_telegram
from app.api.core.permissions import get_business_client_ids
from app.api.core.i18n import _
from app.api.core.notification_access import notification_business_id
from app.api.middleware.rate_limit import SENSITIVE_LIMIT, limiter
from app.db.models.client import Client
from app.db.models.conversation import Conversation, ConversationMessage
from app.db.models.user import User
from app.schemas.inbox import InboxAttachClientIn, InboxConversationOut, InboxMessageOut, InboxReplyIn

router = APIRouter()


def _own(db: Session, business_id: int, conversation_id: int, locale: str, lock: bool = False) -> Conversation:
    query = select(Conversation).where(Conversation.id == conversation_id, Conversation.business_id == business_id)
    row = db.execute(query.with_for_update() if lock else query).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=_("conversation_not_found", locale))
    return row


@router.get("/conversations", response_model=list[InboxConversationOut])
def list_conversations(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = notification_business_id(db, current_user, locale)
    rows = db.execute(
        select(Conversation, Client.full_name)
        # the client comes from this salon's own chat link, so no other salon's card shows here
        .outerjoin(Client, Client.id == Conversation.client_id)
        .where(Conversation.business_id == business_id)
        .order_by(Conversation.last_message_at.desc(), Conversation.id.desc()).limit(200)
    ).all()
    return [InboxConversationOut(id=row.id, channel=row.channel, client_id=row.client_id, client_name=name,
                            title=row.title, last_text=row.last_text, last_message_at=row.last_message_at,
                            unread=row.unread) for row, name in rows]


@router.get("/conversations/{conversation_id}/messages", response_model=list[InboxMessageOut])
def conversation_messages(
    conversation_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """The last 200 messages, oldest first; reading them marks the conversation read."""
    business_id = notification_business_id(db, current_user, locale)
    conversation = _own(db, business_id, conversation_id, locale, lock=True)
    rows = list(db.execute(select(ConversationMessage).where(ConversationMessage.conversation_id == conversation.id)
                           .order_by(ConversationMessage.id.desc()).limit(200)).scalars())
    conversation.unread = 0
    db.commit()
    return [InboxMessageOut(id=m.id, direction=m.direction, text=m.text, status=m.status, error=m.error,
                                   created_at=m.created_at) for m in reversed(rows)]


@router.post("/conversations/{conversation_id}/messages", response_model=InboxMessageOut)
@limiter.limit(SENSITIVE_LIMIT)
def answer_conversation(
    request: Request,
    conversation_id: int,
    payload: InboxReplyIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Send an answer through the salon's own account; what happened is kept with it."""
    business_id = notification_business_id(db, current_user, locale)
    conversation = _own(db, business_id, conversation_id, locale, lock=True)
    message = inbox.reply(db, conversation, current_user, payload.text)
    db.commit()
    return InboxMessageOut(id=message.id, direction=message.direction, text=message.text,
                                  status=message.status, error=message.error, created_at=message.created_at)


@router.post("/conversations/{conversation_id}/client", response_model=InboxConversationOut)
def attach_client(
    conversation_id: int,
    payload: InboxAttachClientIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Attach a lead (or move a conversation) to a client card of this salon; the chat gets linked too."""
    business_id = notification_business_id(db, current_user, locale)
    conversation = _own(db, business_id, conversation_id, locale, lock=True)
    clients = get_business_client_ids(db, business_id)
    person = db.get(Client, payload.client_id)
    if person is None or getattr(person, "deleted_at", None) is not None or (
            clients is not None and payload.client_id not in clients):
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    conversation.client_id = person.id
    if conversation.channel == "telegram" and conversation.external_chat_id.lstrip("-").isdigit():
        # visit messages reach this chat from now on
        salon_telegram.link_chat(db, business_id, person.id, int(conversation.external_chat_id))
    db.commit()
    return InboxConversationOut(id=conversation.id, channel=conversation.channel, client_id=person.id,
                                client_name=person.full_name, title=conversation.title,
                                last_text=conversation.last_text, last_message_at=conversation.last_message_at,
                                unread=conversation.unread)
