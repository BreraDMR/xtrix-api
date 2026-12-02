"""Staff Telegram chats linked to the Xtrix service bot."""
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, String

from app.api.core.clock import utcnow
from app.db.base import Base


class TelegramLink(Base):
    """One chat per account and one account per chat: the bot trusts a chat only through this row."""
    __tablename__ = "telegram_links"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    chat_id = Column(BigInteger, nullable=False, unique=True)
    username = Column(String(64), nullable=True)
    language = Column(String(2), nullable=True)
    linked_at = Column(DateTime, nullable=False, default=utcnow)


class TelegramLinkToken(Base):
    """A one-time /start token made in Xtrix; only its hash is stored."""
    __tablename__ = "telegram_link_tokens"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class TelegramUpdate(Base):
    """Update ids already handled: Telegram resends an update until the webhook answers."""
    __tablename__ = "telegram_updates"

    update_id = Column(BigInteger, primary_key=True, autoincrement=False)
    received_at = Column(DateTime, nullable=False, default=utcnow, index=True)
