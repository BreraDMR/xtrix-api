"""Owners of a salon (I0): several owners with equal rights.

The super owner is the salon's recorded owner (`businesses.owner_user_id`); only they manage the owners
and pay. Every owner, the super owner included, has a row here.
"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer

from app.api.core.clock import utcnow
from app.db.base import Base


class BusinessOwner(Base):
    __tablename__ = "business_owners"

    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    added_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
