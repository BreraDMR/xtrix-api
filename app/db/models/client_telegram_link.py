"""Clients' chats with a salon's own Telegram bot (C2)."""
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, PrimaryKeyConstraint, String, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class ClientTelegramLink(Base):
    """One chat per client and one client per chat, inside one salon."""
    __tablename__ = "client_telegram_links"
    __table_args__ = (
        UniqueConstraint("business_id", "client_id", name="uq_client_telegram_links_client"),
        UniqueConstraint("business_id", "chat_id", name="uq_client_telegram_links_chat"),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True)
    chat_id = Column(BigInteger, nullable=False)
    username = Column(String(64), nullable=True)
    language = Column(String(2), nullable=True)
    linked_at = Column(DateTime, nullable=False, default=utcnow)


class ClientTelegramLinkToken(Base):
    """A one-time /start token for the salon's bot; only its hash is stored."""
    __tablename__ = "client_telegram_link_tokens"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class SalonTelegramUpdate(Base):
    """Update ids already handled per bot: ids are counted by each bot on its own."""
    __tablename__ = "salon_telegram_updates"
    __table_args__ = (PrimaryKeyConstraint("channel_account_id", "update_id"),)

    channel_account_id = Column(Integer, ForeignKey("business_channel_accounts.id", ondelete="CASCADE"), nullable=False)
    update_id = Column(BigInteger, nullable=False, autoincrement=False)
    received_at = Column(DateTime, nullable=False, default=utcnow, index=True)
