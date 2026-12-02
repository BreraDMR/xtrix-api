"""A salon's own choice for one feature of the registry (app/api/core/features.py).

No row means the registry default; a row is written only when the owner flips a switch.
"""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB

from app.api.core.clock import utcnow
from app.db.base import Base


class BusinessFeature(Base):
    __tablename__ = "business_features"

    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True)
    key = Column(String(50), primary_key=True)
    enabled = Column(Boolean, nullable=False)
    config = Column(JSONB, nullable=False, default=dict, server_default="{}")
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
