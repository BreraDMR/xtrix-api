"""A review request after a completed visit and the client's answer (D9).

The link's raw token is minted when the email is rendered; only its digest is kept here.
"""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, SmallInteger, String, Text

from app.api.core.clock import utcnow
from app.db.base import Base


class VisitReview(Base):
    __tablename__ = "visit_reviews"
    __table_args__ = (CheckConstraint("rating IS NULL OR rating BETWEEN 1 AND 5", name="ck_visit_reviews_rating"),)

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True)
    visit_id = Column(Integer, ForeignKey("visits.id", ondelete="CASCADE"), nullable=False, unique=True)
    token_digest = Column(String(64), nullable=True, unique=True)
    rating = Column(SmallInteger, nullable=True)
    comment = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    answered_at = Column(DateTime, nullable=True)
    owner_notified_at = Column(DateTime, nullable=True)
