"""The salon's plan for a month (I5b): revenue in the salon currency and the number of visits."""
from sqlalchemy import CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class SalonPlan(Base):
    __tablename__ = "salon_plans"
    __table_args__ = (
        UniqueConstraint("business_id", "month", name="uq_salon_plans_business_month"),
        CheckConstraint("extract(day from month) = 1", name="ck_salon_plans_month"),
        CheckConstraint("revenue_target IS NULL OR revenue_target >= 0", name="ck_salon_plans_revenue"),
        CheckConstraint("visits_target IS NULL OR visits_target >= 0", name="ck_salon_plans_visits"),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)
    month = Column(Date, nullable=False)  # the first day of the month
    currency = Column(String(3), nullable=False)
    revenue_target = Column(Numeric(14, 2), nullable=True)
    visits_target = Column(Integer, nullable=True)
    updated_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
