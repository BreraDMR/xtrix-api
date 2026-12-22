from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, Numeric, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class ServiceMaterial(Base):
    """R6: a product a service uses up, and how much per service done. Completing a visit writes these off once
    (`app/api/core/material_norms.py`)."""
    __tablename__ = "service_materials"
    __table_args__ = (
        UniqueConstraint("service_id", "product_id", name="uq_service_materials_product"),
        CheckConstraint("quantity > 0", name="ck_service_materials_quantity"),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    service_id = Column(Integer, ForeignKey("services.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    quantity = Column(Numeric(12, 3), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)
