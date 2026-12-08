"""Stock locations and the stock journal (I4).

`products.quantity` stays the salon's total stock. The main location is implicit: its stock is the total
minus what the extra locations hold (`stock_levels`). Receipts, transfers and counts are journal lines.
"""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class StockLocation(Base):
    __tablename__ = "stock_locations"

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(60), nullable=False)
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class StockLevel(Base):
    __tablename__ = "stock_levels"
    __table_args__ = (
        UniqueConstraint("location_id", "product_id", name="uq_stock_levels_location_product"),
        CheckConstraint("quantity >= 0", name="ck_stock_levels_quantity"),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)
    location_id = Column(Integer, ForeignKey("stock_locations.id", ondelete="CASCADE"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    quantity = Column(Numeric(14, 3), nullable=False, default=0)


class StockMovement(Base):
    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint("kind IN ('receipt', 'transfer', 'count')", name="ck_stock_movements_kind"),
        CheckConstraint("quantity <> 0", name="ck_stock_movements_quantity"),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(10), nullable=False)
    # null = the main location; a receipt and a count have only `to_location_id`
    from_location_id = Column(Integer, ForeignKey("stock_locations.id", ondelete="SET NULL"), nullable=True)
    to_location_id = Column(Integer, ForeignKey("stock_locations.id", ondelete="SET NULL"), nullable=True)
    # a receipt and a transfer: how much moved (> 0); a count: the difference found (+ or -)
    quantity = Column(Numeric(14, 3), nullable=False)
    unit_cost = Column(Numeric(14, 2), nullable=True)
    currency = Column(String(3), nullable=True)
    supplier = Column(String(120), nullable=True)
    note = Column(String(300), nullable=True)
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    occurred_at = Column(DateTime, nullable=False, default=utcnow)
    created_at = Column(DateTime, nullable=False, default=utcnow)
