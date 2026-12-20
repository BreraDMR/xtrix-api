"""A salon's own account at a messaging provider (C1): its SMTP, Twilio number or Telegram bot.

The keys are one AES-GCM blob (app.api.core.channel_accounts); only the sender is kept in clear.
"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, LargeBinary, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB

from app.api.core.clock import utcnow
from app.db.base import Base


class BusinessChannelAccount(Base):
    __tablename__ = "business_channel_accounts"
    # one account per channel and salon: the channel order (C4) picks channels, not accounts
    __table_args__ = (UniqueConstraint("business_id", "channel", name="uq_business_channel_accounts_channel"),)

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    channel = Column(String(16), nullable=False)
    provider = Column(String(32), nullable=False)
    # From address, phone number or bot username, as the client sees it
    sender = Column(String(255), nullable=False)
    key_id = Column(String(32), nullable=False)
    nonce = Column(LargeBinary, nullable=False)
    ciphertext = Column(LargeBinary, nullable=False)
    # unverified until a test message went through (C1 next step), failed with last_error after that
    status = Column(String(16), nullable=False, default="unverified")
    last_error = Column(String(255), nullable=True)
    # a bot's webhook secret (C2), as sha256: Telegram sends the secret back with every update
    webhook_secret_hash = Column(String(64), nullable=True)
    # C6: not secret - {"whatsapp_templates": {kind: {content_sid, variables}}}
    options = Column(JSONB, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
