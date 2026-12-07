"""The salon's resources (H5): rooms and equipment that limit how many visits run at once.

A resource has a quantity (two pedicure chairs = 2). Each linked service takes one unit for the
time of its visit item, buffers included. Archiving a resource stops it limiting anything.
"""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class Resource(Base):
    __tablename__ = "resources"
    __table_args__ = (CheckConstraint("quantity >= 1", name="ck_resources_quantity"),)

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    quantity = Column(Integer, nullable=False, default=1, server_default="1")
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class ServiceResource(Base):
    __tablename__ = "service_resources"
    __table_args__ = (UniqueConstraint("service_id", "resource_id", name="uq_service_resources_pair"),)

    id = Column(Integer, primary_key=True)
    service_id = Column(Integer, ForeignKey("services.id", ondelete="CASCADE"), nullable=False, index=True)
    resource_id = Column(Integer, ForeignKey("resources.id", ondelete="CASCADE"), nullable=False, index=True)
