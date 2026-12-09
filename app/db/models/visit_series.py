"""A series of recurring visits (H1): the rule it was booked with; the visits point at it."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String

from app.api.core.clock import utcnow
from app.db.base import Base


class VisitSeries(Base):
    __tablename__ = "visit_series"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    every = Column(String(8), nullable=False)  # day | week
    interval = Column(Integer, nullable=False)
    count = Column(Integer, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
