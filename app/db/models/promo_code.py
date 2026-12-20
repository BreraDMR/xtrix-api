"""A salon's promo code (I6a): a discount at payment, booked as a loyalty `spent` row that carries only
the discount and points back here. Codes are switched off, never deleted - the ledger keeps pointing at them."""
from sqlalchemy import (Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, Numeric, String,
                        UniqueConstraint)

from app.api.core.clock import utcnow
from app.db.base import Base


class PromoCode(Base):
    __tablename__ = "promo_codes"
    __table_args__ = (
        # stored upper-case, so one word is one code whatever the case it is typed in
        UniqueConstraint("business_id", "code", name="uq_promo_codes_business_code"),
        CheckConstraint("code = upper(code) AND length(code) BETWEEN 3 AND 32", name="ck_promo_codes_code"),
        CheckConstraint("(percent IS NULL) <> (amount IS NULL)", name="ck_promo_codes_one_kind"),
        CheckConstraint("percent IS NULL OR (percent > 0 AND percent <= 100)", name="ck_promo_codes_percent"),
        CheckConstraint("amount IS NULL OR (amount > 0 AND currency IS NOT NULL)", name="ck_promo_codes_amount"),
        CheckConstraint("max_uses IS NULL OR max_uses > 0", name="ck_promo_codes_max_uses"),
        CheckConstraint("starts_on IS NULL OR ends_on IS NULL OR starts_on <= ends_on", name="ck_promo_codes_dates"),
    )

    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(32), nullable=False)
    percent = Column(Numeric(5, 2), nullable=True)
    amount = Column(Numeric(18, 2), nullable=True)
    currency = Column(String(3), nullable=True)
    starts_on = Column(Date, nullable=True)
    ends_on = Column(Date, nullable=True)
    max_uses = Column(Integer, nullable=True)
    once_per_client = Column(Boolean, nullable=False, default=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
