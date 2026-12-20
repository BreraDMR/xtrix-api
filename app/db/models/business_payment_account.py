"""A salon's own payment account at the provider (Stripe Connect Express), for client deposits."""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, false

from app.api.core.clock import utcnow
from app.db.base import Base


class BusinessPaymentAccount(Base):
    __tablename__ = "business_payment_accounts"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, unique=True)
    provider = Column(String(16), nullable=False, default="stripe")
    account_id = Column(String(64), nullable=False, unique=True)
    # mirrored from the provider; the provider stays the source of truth
    charges_enabled = Column(Boolean, nullable=False, default=False, server_default=false())
    payouts_enabled = Column(Boolean, nullable=False, default=False, server_default=false())
    details_submitted = Column(Boolean, nullable=False, default=False, server_default=false())
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
