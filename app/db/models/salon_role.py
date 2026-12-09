"""A salon's own role (I1): a level for each section, and whether contacts or amounts are hidden."""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String

from app.api.core.clock import utcnow
from app.db.base import Base


class SalonRole(Base):
    __tablename__ = "salon_roles"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(60), nullable=False)
    sections = Column(JSON, nullable=False, default=dict)
    hide_contacts = Column(Boolean, nullable=False, default=False, server_default="false")
    hide_amounts = Column(Boolean, nullable=False, default=False, server_default="false")
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
