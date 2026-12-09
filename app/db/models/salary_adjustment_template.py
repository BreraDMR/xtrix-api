"""F3b: a bonus or deduction template of a salon - a name, a type and a default sum for the adjustment form."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, Numeric, String

from app.api.core.clock import utcnow
from app.db.base import Base

TEMPLATE_TYPES = ('bonus', 'penalty', 'overtime', 'allowance', 'deduction')


class SalaryAdjustmentTemplate(Base):
    __tablename__ = 'salary_adjustment_templates'
    __table_args__ = (
        CheckConstraint(f"type IN {TEMPLATE_TYPES}", name='ck_salary_adjustment_templates_type'),
        CheckConstraint('amount >= 0', name='ck_salary_adjustment_templates_amount'),
    )
    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    type = Column(String(12), nullable=False)
    # the default sum, always positive: penalty and deduction take it off
    amount = Column(Numeric(18, 2), nullable=False)
    # NULL - the calculation's currency
    currency = Column(String(3), nullable=True)
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
