"""R23: the price a payer pays for a plan, and the rise they were told about."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class SubscriptionPriceLock(Base):
    __tablename__ = "subscription_price_locks"
    __table_args__ = (UniqueConstraint("user_id", "plan_id", name="uq_subscription_price_lock"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    plan_id = Column(Integer, ForeignKey("subscription_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    price = Column(Numeric(12, 2), nullable=False)
    currency = Column(String(3), nullable=False)
    # a change the payer was told about; it starts with the first renewal on or after next_price_from
    next_price = Column(Numeric(12, 2), nullable=True)
    next_price_from = Column(DateTime, nullable=True)
    noticed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
