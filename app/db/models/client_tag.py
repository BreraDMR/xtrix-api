"""The salon's colour for a client tag (D2).

Tags themselves stay in the client card (client_business_relations.tags); this only remembers which colour
the salon gave a tag. One row per salon and tag, matched case-insensitively through name_key.
"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class ClientTagColor(Base):
    __tablename__ = "client_tag_colors"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(40), nullable=False)
    name_key = Column(String(40), nullable=False)
    color = Column(String(16), nullable=False)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (UniqueConstraint("business_id", "name_key", name="uq_client_tag_colors_business_name"),)
