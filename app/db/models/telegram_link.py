"""Staff Telegram chats linked to the Xtrix service bot."""
from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Index, Integer, String, false, text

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
    # second factor: after the password, a one-time code comes to this chat (N2)
    login_codes = Column(Boolean, nullable=False, default=False, server_default=false())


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


class TelegramLoginCode(Base):
    """A six-digit code sent to the linked chat, for logging in or for changing the login-code setting.

    Made when the bot message is rendered, so only this keyed hash exists outside the chat.
    """
    __tablename__ = "telegram_login_codes"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    purpose = Column(String(16), nullable=False)  # "login" or "setup"
    code_hash = Column(String(64), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


JOIN_OPEN = ("name", "salon", "email", "pending")


class TelegramJoinRequest(Base):
    """"I work at salon X" from a chat without an account (N1).

    The status walks the questions (name, salon, email), then waits for a platform admin (pending) and ends as
    approved, declined or cancelled. Approving only tells the salon owner; the chat gets no access by it.
    """
    __tablename__ = "telegram_join_requests"
    __table_args__ = (
        # one open request per chat: a second /join doesn't ping the admins again
        Index("uq_telegram_join_requests_open_chat", "chat_id", unique=True,
              postgresql_where=text("status IN ('name', 'salon', 'email', 'pending')")),
    )

    id = Column(Integer, primary_key=True)
    chat_id = Column(BigInteger, nullable=False, index=True)
    username = Column(String(64), nullable=True)
    language = Column(String(2), nullable=True)
    status = Column(String(16), nullable=False)
    full_name = Column(String(120), nullable=True)
    salon_name = Column(String(120), nullable=True)
    email = Column(String(254), nullable=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="SET NULL"), nullable=True)
    decided_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
