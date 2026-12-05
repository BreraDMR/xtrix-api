"""Our own invoices for subscription payments: one per payment, a gapless yearly series, kept 10 years."""
from sqlalchemy import JSON, Column, Date, DateTime, ForeignKey, Integer, LargeBinary, Numeric, String, UniqueConstraint

from app.api.core.clock import utcnow
from app.db.base import Base


class InvoiceSeries(Base):
    __tablename__ = "invoice_series"

    year = Column(Integer, primary_key=True, autoincrement=False)
    last_number = Column(Integer, nullable=False, default=0)


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (UniqueConstraint("year", "sequence", name="uq_invoices_year_sequence"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="SET NULL"), nullable=True, index=True)
    transaction_id = Column(Integer, ForeignKey("transactions.id"), nullable=False, unique=True)
    number = Column(String(20), nullable=False, unique=True)
    year = Column(Integer, nullable=False)
    sequence = Column(Integer, nullable=False)
    issued_on = Column(Date, nullable=False)
    supplied_on = Column(Date, nullable=False)
    due_on = Column(Date, nullable=False)
    currency = Column(String(3), nullable=False)
    total = Column(Numeric(12, 2), nullable=False)
    # filled only when the seller is a VAT payer
    base = Column(Numeric(12, 2), nullable=True)
    vat = Column(Numeric(12, 2), nullable=True)
    vat_rate = Column(Numeric(5, 2), nullable=True)
    # the invoice keeps what was true when issued, later edits of either party change nothing
    seller = Column(JSON, nullable=False)
    buyer = Column(JSON, nullable=False)
    lines = Column(JSON, nullable=False)
    pdf = Column(LargeBinary, nullable=False)
    # "card" (paid when issued) or "bank_transfer" (paid_at set by a platform admin, I3)
    method = Column(String(16), nullable=False, default="card", server_default="card")
    paid_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
