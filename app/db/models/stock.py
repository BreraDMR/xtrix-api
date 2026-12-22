"""Stock locations, the stock journal and product sales (I4).

`products.quantity` stays the salon's total stock. The main location is implicit: its stock is the total
minus what the extra locations hold (`stock_levels`). Receipts, transfers and counts are journal lines.
"""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint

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
        CheckConstraint("kind IN ('receipt', 'transfer', 'count', 'sale', 'return')", name="ck_stock_movements_kind"),
        CheckConstraint("quantity <> 0", name="ck_stock_movements_quantity"),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(10), nullable=False)
    # null = the main location; a receipt and a count have only `to_location_id`
    from_location_id = Column(Integer, ForeignKey("stock_locations.id", ondelete="SET NULL"), nullable=True)
    to_location_id = Column(Integer, ForeignKey("stock_locations.id", ondelete="SET NULL"), nullable=True)
    # a receipt, transfer, sale or return: how much moved (> 0); a count: the difference found (+ or -)
    quantity = Column(Numeric(14, 3), nullable=False)
    unit_cost = Column(Numeric(14, 2), nullable=True)
    currency = Column(String(3), nullable=True)
    supplier = Column(String(120), nullable=True)
    note = Column(String(300), nullable=True)
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    occurred_at = Column(DateTime, nullable=False, default=utcnow)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class ProductSale(Base):
    """A product sold over the counter or at a visit (I4b). Its money lands on the account of its payment
    method when the account is read; voiding puts the stock back and takes the money off."""
    __tablename__ = "product_sales"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_product_sales_quantity"),
        CheckConstraint("unit_price >= 0 AND total >= 0", name="ck_product_sales_money"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_product_sales_currency"),
        CheckConstraint("payment_method IN ('cash', 'card', 'transfer', 'other')", name="ck_product_sales_method"),
        UniqueConstraint("business_id", "client_request_id", name="uq_product_sales_request"),
        Index("ix_product_sales_business_sold_at", "business_id", "sold_at"),
        Index("ix_product_sales_business_specialist", "business_id", "specialist_id"),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    location_id = Column(Integer, ForeignKey("stock_locations.id", ondelete="SET NULL"), nullable=True)
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="SET NULL"), nullable=True)
    visit_id = Column(Integer, ForeignKey("visits.id", ondelete="SET NULL"), nullable=True)
    quantity = Column(Numeric(14, 3), nullable=False)
    unit_price = Column(Numeric(14, 2), nullable=False)
    total = Column(Numeric(14, 2), nullable=False)
    currency = Column(String(3), nullable=False)
    payment_method = Column(String(10), nullable=False)
    note = Column(String(300), nullable=True)
    client_request_id = Column(String(64), nullable=True)
    sold_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # the master the sale counts for in payroll (R1); NULL - nobody
    specialist_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    sold_at = Column(DateTime, nullable=False, default=utcnow)
    voided_at = Column(DateTime, nullable=True)
    void_reason = Column(String(300), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
