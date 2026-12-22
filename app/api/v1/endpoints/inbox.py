"""The salon's inbox (C5): conversations with clients and leads.

The owner sees all of it. Staff who may edit clients (Damir, 06.12) see the leads and the conversations of
the clients they have access to; the AI mode stays the owner's (notification-level)."""
from dataclasses import dataclass
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import inbox, salon_telegram
from app.api.core.permissions import (can_edit_clients, get_accessible_client_ids, get_business_client_ids,
                                      get_staff_record, staff_business_id)
from app.api.core.i18n import _
from app.api.core.notification_access import notification_business_id
from app.api.middleware.rate_limit import SENSITIVE_LIMIT, limiter
from app.db.models.client import Client
from app.db.models.conversation import Conversation, ConversationMessage
from app.db.models.user import User
from app.schemas.inbox import (AiPauseIn, AiSettingsIn, AiSettingsOut, InboxAttachClientIn, InboxConversationOut,
                               InboxMessageOut, InboxReplyIn, SuggestionSendIn)
from app.db.models.business import Business

router = APIRouter()


@dataclass
class _Scope:
    business_id: int
    # None - every conversation of the salon; else leads and these clients' conversations
    client_ids: Optional[set[int]] = None
    hide_contacts: bool = False

    def visible(self, conversation: Conversation) -> bool:
        return self.client_ids is None or conversation.client_id is None or conversation.client_id in self.client_ids

    def title(self, conversation: Conversation) -> str:
        # SMS and WhatsApp leads are titled by their number
        if self.hide_contacts and conversation.title and conversation.title == conversation.external_chat_id:
            return "•••" + conversation.title[-2:]
        return conversation.title


def _scope(db: Session, user: User, locale: str) -> _Scope:
    from app.api.core.section_access import contacts_hidden
    staff = get_staff_record(db, user)
    if staff is None:
        return _Scope(notification_business_id(db, user, locale))
    business_id = staff_business_id(db, staff)
    if business_id is None or not can_edit_clients(user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    assigned = (staff.permissions or {}).get("assigned_client_ids")
    # without a list of own clients staff have every client of the salon - no id list to carry around
    client_ids = (get_accessible_client_ids(db, user) or set()) if assigned else None
    return _Scope(business_id, client_ids, contacts_hidden(db, user))


def _own(db: Session, scope: _Scope, conversation_id: int, locale: str, lock: bool = False) -> Conversation:
    query = select(Conversation).where(Conversation.id == conversation_id,
                                       Conversation.business_id == scope.business_id)
    row = db.execute(query.with_for_update() if lock else query).scalar_one_or_none()
    if row is None or not scope.visible(row):
        raise HTTPException(status_code=404, detail=_("conversation_not_found", locale))
    return row


@router.get("/conversations", response_model=list[InboxConversationOut])
def list_conversations(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    scope = _scope(db, current_user, locale)
    query = (select(Conversation, Client.full_name)
             # the client comes from this salon's own chat link, so no other salon's card shows here
             .outerjoin(Client, Client.id == Conversation.client_id)
             .where(Conversation.business_id == scope.business_id))
    if scope.client_ids is not None:
        query = query.where(Conversation.client_id.is_(None) | Conversation.client_id.in_(scope.client_ids))
    rows = db.execute(query.order_by(Conversation.last_message_at.desc(), Conversation.id.desc()).limit(200)).all()
    return [InboxConversationOut(id=row.id, channel=row.channel, client_id=row.client_id, client_name=name,
                            title=scope.title(row), last_text=row.last_text, last_message_at=row.last_message_at,
                            unread=row.unread, ai_paused=row.ai_paused) for row, name in rows]


@router.get("/conversations/{conversation_id}/messages", response_model=list[InboxMessageOut])
def conversation_messages(
    conversation_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """The last 200 messages, oldest first; reading them marks the conversation read."""
    scope = _scope(db, current_user, locale)
    conversation = _own(db, scope, conversation_id, locale, lock=True)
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
    scope = _scope(db, current_user, locale)
    conversation = _own(db, scope, conversation_id, locale, lock=True)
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
    scope = _scope(db, current_user, locale)
    conversation = _own(db, scope, conversation_id, locale, lock=True)
    clients = get_business_client_ids(db, scope.business_id) if scope.client_ids is None else scope.client_ids
    person = db.get(Client, payload.client_id)
    if person is None or getattr(person, "deleted_at", None) is not None or (
            clients is not None and payload.client_id not in clients):
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    conversation.client_id = person.id
    if conversation.channel == "telegram" and conversation.external_chat_id.lstrip("-").isdigit():
        # visit messages reach this chat from now on
        salon_telegram.link_chat(db, scope.business_id, person.id, int(conversation.external_chat_id))
    db.commit()
    return InboxConversationOut(id=conversation.id, channel=conversation.channel, client_id=person.id,
                                client_name=person.full_name, title=scope.title(conversation),
                                last_text=conversation.last_text, last_message_at=conversation.last_message_at,
                                unread=conversation.unread)


def _out(message: ConversationMessage) -> InboxMessageOut:
    return InboxMessageOut(id=message.id, direction=message.direction, text=message.text, status=message.status,
                           error=message.error, created_at=message.created_at)


@router.get("/ai-settings", response_model=AiSettingsOut, summary="The AI administrator's mode (C10)")
def get_ai_settings(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                    locale: str = Depends(deps.get_locale)):
    from app.api.core import features
    # staff read it (suggestions to send), only the owner changes it
    business_id = _scope(db, current_user, locale).business_id
    business = db.get(Business, business_id)
    return AiSettingsOut(mode=business.ai_admin_mode, enabled=features.is_enabled(db, business_id, "ai_admin"))


@router.put("/ai-settings", response_model=AiSettingsOut, summary="Change the AI administrator's mode (C10)")
def put_ai_settings(payload: AiSettingsIn, db: Session = Depends(deps.get_db),
                    current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    from app.api.core import features
    business_id = notification_business_id(db, current_user, locale)
    business = db.get(Business, business_id)
    business.ai_admin_mode = payload.mode
    db.commit()
    return AiSettingsOut(mode=business.ai_admin_mode, enabled=features.is_enabled(db, business_id, "ai_admin"))


@router.post("/conversations/{conversation_id}/ai", response_model=InboxConversationOut,
             summary="Take the conversation over from the AI, or give it back (C10)")
def pause_ai(conversation_id: int, payload: AiPauseIn, db: Session = Depends(deps.get_db),
             current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    scope = _scope(db, current_user, locale)
    conversation = _own(db, scope, conversation_id, locale, lock=True)
    conversation.ai_paused = payload.paused
    if payload.paused:
        conversation.ai_pending_since = None
    db.commit()
    return InboxConversationOut(id=conversation.id, channel=conversation.channel, client_id=conversation.client_id,
                                title=scope.title(conversation), last_text=conversation.last_text,
                                last_message_at=conversation.last_message_at, unread=conversation.unread,
                                ai_paused=conversation.ai_paused)


@router.post("/conversations/{conversation_id}/messages/{message_id}/send", response_model=InboxMessageOut,
             summary="Send the AI's suggested answer, as it is or edited (C10)")
@limiter.limit(SENSITIVE_LIMIT)
def send_suggestion(request: Request, conversation_id: int, message_id: int, payload: SuggestionSendIn,
                    db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                    locale: str = Depends(deps.get_locale)):
    from app.api.core.clock import utcnow
    scope = _scope(db, current_user, locale)
    conversation = _own(db, scope, conversation_id, locale, lock=True)
    message = db.execute(select(ConversationMessage).where(
        ConversationMessage.id == message_id, ConversationMessage.conversation_id == conversation.id,
    ).with_for_update()).scalar_one_or_none()
    if message is None:
        raise HTTPException(status_code=404, detail=_("conversation_not_found", locale))
    if message.status != "suggested":
        raise HTTPException(status_code=409, detail={"code": "suggestion_already_sent",
                                                     "message": _("suggestion_already_sent", locale)})
    text = (payload.text or "").strip() or message.text
    result = inbox._send(db, conversation, text)
    now = utcnow()
    message.text, message.user_id, message.created_at = text, current_user.id, now
    message.status, message.error = result.status, (result.error or None) and result.error[:100]
    conversation.last_text, conversation.last_message_at = text[:200], now
    db.commit()
    return _out(message)
