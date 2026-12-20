"""The salon's money accounts (I3): cash desk, bank, card terminal - and their own movements.

Visits and expenses are not copied here: they land on the account of their payment method when the
balance is read. Only what exists nowhere else is stored: transfers, manual income or outgoings and imported bank lines.
"""
from sqlalchemy import JSON, CheckConstraint, Column, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, text

from app.api.core.clock import utcnow
from app.db.base import Base

ACCOUNT_KINDS = ("cash", "bank", "card", "other")


class MoneyAccount(Base):
    __tablename__ = "money_accounts"
    __table_args__ = (
        CheckConstraint("kind IN ('cash', 'bank', 'card', 'other')", name="ck_money_accounts_kind"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_money_accounts_currency"),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(60), nullable=False)
    kind = Column(String(10), nullable=False)
    currency = Column(String(3), nullable=False)
    opening_balance = Column(Numeric(14, 2), nullable=False, default=0)
    opening_date = Column(Date, nullable=False)
    payment_methods = Column(JSON, nullable=False, default=list)
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class MoneyAccountEntry(Base):
    __tablename__ = "money_account_entries"
    __table_args__ = (
        CheckConstraint("amount <> 0", name="ck_money_account_entries_amount"),
        CheckConstraint("kind IN ('transfer', 'manual', 'import')", name="ck_money_account_entries_kind"),
        # a bank statement line is imported once (I3c)
        Index("uq_money_account_entries_external_ref", "account_id", "external_ref", unique=True,
              postgresql_where=text("external_ref IS NOT NULL")),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(Integer, ForeignKey("money_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(10), nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)  # + in, - out
    # a transfer: the other account of the pair
    counterpart_account_id = Column(Integer, ForeignKey("money_accounts.id", ondelete="SET NULL"), nullable=True)
    note = Column(String(300), nullable=True)
    # an imported bank line: the bank's id of it, or a fingerprint when the file has none
    external_ref = Column(String(64), nullable=True)
    occurred_at = Column(DateTime, nullable=False, default=utcnow, index=True)
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
