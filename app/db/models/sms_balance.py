"""A salon's prepaid SMS parts and the journal of how they came and went (XT-1229)."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, Numeric, String, text

from app.api.core.clock import utcnow
from app.db.base import Base

LEDGER_KINDS = ("purchase", "gift", "grant", "spend", "refund")


class SmsBalance(Base):
    """What is left now; every change of it has a journal row in the same transaction."""
    __tablename__ = "sms_balances"
    __table_args__ = (CheckConstraint("parts_left >= 0", name="ck_sms_balances_parts_left"),)

    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True)
    parts_left = Column(Integer, nullable=False, default=0, server_default="0")
    # what the balance was right after the last top-up; the warnings compare with it
    full_level = Column(Integer, nullable=False, default=0, server_default="0")
    low_warned_at = Column(DateTime, nullable=True)
    empty_warned_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class SmsLedger(Base):
    """Append-only: a trigger refuses UPDATE and DELETE, a mistake is fixed by another row."""
    __tablename__ = "sms_ledger"
    __table_args__ = (
        CheckConstraint("kind IN ('purchase', 'gift', 'grant', 'spend', 'refund')", name="ck_sms_ledger_kind"),
        CheckConstraint("(kind = 'spend' AND parts < 0) OR (kind <> 'spend' AND parts > 0)", name="ck_sms_ledger_sign"),
        CheckConstraint("kind NOT IN ('spend', 'refund') OR (outbox_id IS NOT NULL AND attempt IS NOT NULL)",
                        name="ck_sms_ledger_message"),
        CheckConstraint("kind <> 'purchase' OR (stripe_session_id IS NOT NULL AND amount IS NOT NULL "
                        "AND currency IS NOT NULL)", name="ck_sms_ledger_purchase"),
        # each fact once, whatever repeats: a worker's try, a delivery report, a webhook
        Index("uq_sms_ledger_spend", "outbox_id", "attempt", unique=True, postgresql_where=text("kind = 'spend'")),
        Index("uq_sms_ledger_refund", "outbox_id", "attempt", unique=True, postgresql_where=text("kind = 'refund'")),
        Index("uq_sms_ledger_purchase", "stripe_session_id", unique=True, postgresql_where=text("kind = 'purchase'")),
        Index("uq_sms_ledger_gift", "business_id", unique=True, postgresql_where=text("kind = 'gift'")),
        Index("ix_sms_ledger_business", "business_id", "id"),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="RESTRICT"), nullable=False)
    kind = Column(String(16), nullable=False)
    # signed: a spend is negative
    parts = Column(Integer, nullable=False)
    # no foreign key: the outbox is cleaned after its retention period, the journal stays
    outbox_id = Column(Integer, nullable=True)
    # counts the charges of one message, not the worker's attempts: those start over after a manual retry
    attempt = Column(Integer, nullable=True)
    stripe_session_id = Column(String(255), nullable=True)
    amount = Column(Numeric(12, 2), nullable=True)
    currency = Column(String(3), nullable=True)
    note = Column(String(300), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
