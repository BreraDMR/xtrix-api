"""The salon's inbox (C5): one conversation per salon, channel and chat, and its messages."""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("business_id", "channel", "external_chat_id", name="uq_conversations_chat"),)

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    # no client yet: a lead from an unknown chat
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="SET NULL"), nullable=True, index=True)
    channel = Column(String(16), nullable=False)
    external_chat_id = Column(String(64), nullable=False)
    # what the chat calls itself, for a lead without a client card
    title = Column(String(120), nullable=False, default="")
    last_text = Column(String(200), nullable=False, default="")
    last_message_at = Column(DateTime, nullable=False, default=utcnow, index=True)
    unread = Column(Integer, nullable=False, default=0)
    # C10: a staff member took over - the AI stays out until resumed; a client's message waiting for the AI
    ai_paused = Column(Boolean, nullable=False, default=False, server_default='false')
    ai_pending_since = Column(DateTime, nullable=True)
    # R14: the language the client writes in, as the models recognised it
    client_language = Column(String(5), nullable=True)
    # C5: the last client's message the AI has read for health facts (not a FK: messages come and go)
    health_read_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    direction = Column(String(3), nullable=False)  # in | out
    text = Column(Text, nullable=False)
    # who answered from Xtrix; empty for the client's messages
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # outgoing: sent | captured | skipped | failed; incoming: received
    status = Column(String(16), nullable=False)
    error = Column(String(100), nullable=True)
    # R14. `text` is always what the client wrote or got. An answer sent translated keeps what the
    # person wrote; a client's message keeps its translation for the reader.
    original_text = Column(Text, nullable=True)
    original_language = Column(String(5), nullable=True)
    translation = Column(Text, nullable=True)
    # in: the reader's language; out: the language the client got
    translation_language = Column(String(5), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
