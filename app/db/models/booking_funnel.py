from sqlalchemy import Column, Date, ForeignKey, Integer, String, UniqueConstraint

from app.db.base import Base


class BookingFunnelDay(Base):
    """R20: one counter per salon, salon-local day, funnel step and link source.

    Deliberately nothing about the visitor: no id, no cookie, no address."""
    __tablename__ = "booking_funnel_days"
    __table_args__ = (UniqueConstraint("business_id", "day", "step", "source", name="uq_booking_funnel_day"),)

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    day = Column(Date, nullable=False)
    step = Column(String(16), nullable=False)
    # utm_source of the booking link, "" when the page was opened without one
    source = Column(String(100), nullable=False, default="")
    count = Column(Integer, nullable=False, default=0)
