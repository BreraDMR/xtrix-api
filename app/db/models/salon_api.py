"""R22: the salon's read-only API keys and outgoing webhooks."""
from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, true

from app.api.core.clock import utcnow
from app.db.base import Base


class SalonApiKey(Base):
    """Only the hash of the key is kept; the owner sees the key once, when it is issued."""
    __tablename__ = "salon_api_keys"
    __table_args__ = (UniqueConstraint("key_hash", name="uq_salon_api_keys_hash"),)

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(60), nullable=False)
    # the first characters of the key, to tell keys apart in the list
    prefix = Column(String(16), nullable=False)
    key_hash = Column(String(64), nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    last_used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)


class SalonWebhook(Base):
    """Where the salon wants visit events. The secret signs every delivery, so it is kept as is."""
    __tablename__ = "salon_webhooks"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    url = Column(String(500), nullable=False)
    secret = Column(String(64), nullable=False)
    events = Column(JSON, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, server_default=true())
    created_at = Column(DateTime, nullable=False, default=utcnow)
    last_status = Column(String(16), nullable=True)
    last_error = Column(String(200), nullable=True)
    last_attempt_at = Column(DateTime, nullable=True)


class SalonWebhookDelivery(Base):
    __tablename__ = "salon_webhook_deliveries"

    id = Column(Integer, primary_key=True)
    webhook_id = Column(Integer, ForeignKey("salon_webhooks.id", ondelete="CASCADE"), nullable=False, index=True)
    event = Column(String(32), nullable=False)
    payload = Column(JSON, nullable=False)
    # pending -> sent | failed
    status = Column(String(16), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=False, default=utcnow)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    sent_at = Column(DateTime, nullable=True)
    response_code = Column(Integer, nullable=True)
