"""A saved client segment (D3): a named set of the client list's filters, shared in one salon.

Nothing is stored per client - the count is the list's own query, run when asked.
"""
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class ClientSegment(Base):
    __tablename__ = "client_segments"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    name_key = Column(String(80), nullable=False)
    # the client list's query parameters: q, gender, attendance, field_id, field_value, tag, segment
    filters = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (UniqueConstraint("business_id", "name_key", name="uq_client_segments_business_name"),)
