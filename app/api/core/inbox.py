"""The salon's inbox (C5): incoming chat messages and answers written in Xtrix.

One conversation per salon, channel and chat. A chat linked to a client card is that client's
conversation; an unknown chat is a lead until it gets linked. Answers leave through the salon's
own account for the channel only; capture and the pilot apply as for every message.
"""
from typing import Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.notification_transport import DeliveryResult, OutboundMessage, get_notification_transport
from app.db.models.conversation import Conversation, ConversationMessage
from app.db.models.user import User

MAX_TEXT = 4096


def _conversation(db: Session, business_id: int, channel: str, chat_id: str) -> Conversation:
    db.execute(pg_insert(Conversation).values(
        business_id=business_id, channel=channel, external_chat_id=chat_id, title="", last_text="",
        last_message_at=utcnow(), unread=0, created_at=utcnow(),
    ).on_conflict_do_nothing(constraint="uq_conversations_chat"))
    return db.execute(select(Conversation).where(
        Conversation.business_id == business_id, Conversation.channel == channel,
        Conversation.external_chat_id == chat_id,
    ).with_for_update()).scalar_one()


def window_open(db: Session, business_id: int, channel: str, chat_id: str, hours: int = 24) -> bool:
    """C6: the client wrote on this channel within the last day - WhatsApp lets the business answer freely."""
    from datetime import timedelta
    since = utcnow() - timedelta(hours=hours)
    return db.query(ConversationMessage.id).join(Conversation, Conversation.id == ConversationMessage.conversation_id).filter(
        Conversation.business_id == business_id, Conversation.channel == channel,
        Conversation.external_chat_id == chat_id, ConversationMessage.direction == "in",
        ConversationMessage.created_at >= since).first() is not None


def record_inbound(db: Session, business_id: int, channel: str, chat_id: str, text: str, *,
                   title: str = "", client_id: Optional[int] = None) -> ConversationMessage:
    """The client's message; the caller commits."""
    conversation = _conversation(db, business_id, channel, chat_id)
    now = utcnow()
    if client_id is not None:
        # a lead that got linked since belongs to the client from now on
        conversation.client_id = client_id
    if title:
        conversation.title = title[:120]
    conversation.last_text = text[:200]
    conversation.last_message_at = now
    conversation.unread = (conversation.unread or 0) + 1
    message = ConversationMessage(conversation_id=conversation.id, direction="in", text=text[:MAX_TEXT],
                                  status="received", created_at=now)
    db.add(message)
    # C11: chats of the owner's own Telegram account are personal - never handed to the AI administrator
    if channel != "tg_business" and not conversation.ai_paused and conversation.ai_pending_since is None:
        from app.api.core import features
        if features.is_enabled(db, business_id, "ai_admin"):
            # C10: the worker hands it to the AI administrator
            conversation.ai_pending_since = now
    db.flush()
    return message


def _send(db: Session, conversation: Conversation, text: str) -> DeliveryResult:
    from app.api.core import channel_accounts

    message = OutboundMessage(channel=conversation.channel, recipient=conversation.external_chat_id, text=text)
    platform = get_notification_transport()
    if platform.name != "live":
        return platform.send(message)
    from app.api.core.notification_transport import CHANNEL_CAPABILITIES
    rules = CHANNEL_CAPABILITIES.get(conversation.channel)
    if rules and not rules.can_start_conversation and rules.reply_window_hours and not window_open(
            db, conversation.business_id, conversation.channel, conversation.external_chat_id, rules.reply_window_hours):
        # C12: Instagram takes an answer only within a day of the client's last message; no call that must fail
        return DeliveryResult("skipped", platform.name, error=f"{conversation.channel}_window_closed")
    salon = channel_accounts.salon_transport(db, conversation.business_id, conversation.channel)
    if salon is None:
        # never the platform's own sender: the client wrote to the salon, not to Xtrix
        error = "pilot_delivery_disabled" if not settings.channel_open(conversation.channel) else "salon_bot_unavailable"
        return DeliveryResult("skipped", platform.name, error=error)
    return salon.send(message)


def reply(db: Session, conversation: Conversation, user: User, text: str, *, original: Optional[str] = None,
          original_language: Optional[str] = None, language: Optional[str] = None) -> ConversationMessage:
    """Send the answer now and keep it with what happened; the caller commits.

    R14: `text` is what the client gets; a translated answer keeps what the person wrote in `original`.
    """
    result = _send(db, conversation, text)
    now = utcnow()
    # C10: a person answered - the AI stays out of this conversation until someone resumes it
    conversation.ai_paused = True
    conversation.ai_pending_since = None
    message = ConversationMessage(conversation_id=conversation.id, direction="out", text=text, user_id=user.id,
                                  status=result.status, error=(result.error or None) and result.error[:100],
                                  original_text=original, original_language=original and original_language,
                                  translation_language=original and language, created_at=now)
    db.add(message)
    conversation.last_text = text[:200]
    conversation.last_message_at = now
    db.flush()
    return message
