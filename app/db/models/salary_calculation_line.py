"""F2: a line of a payroll calculation - one own service of a completed visit; derived, rewritten on every recount."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, Numeric, String, text
from sqlalchemy.dialects.postgresql import JSONB

from app.db.base import Base


class SalaryCalculationLine(Base):
    __tablename__ = 'salary_calculation_lines'
    __table_args__ = (CheckConstraint("kind IN ('percent', 'fixed')", name='ck_salary_calculation_lines_kind'),)
    id = Column(Integer, primary_key=True)
    salary_calculation_id = Column(Integer, ForeignKey('salary_calculations.id', ondelete='CASCADE'), nullable=False,
                                   index=True)
    visit_id = Column(Integer, ForeignKey('visits.id', ondelete='SET NULL'), nullable=True)
    visit_item_id = Column(Integer, nullable=True)
    service_id = Column(Integer, nullable=True)
    service_name = Column(String, nullable=True)
    visit_date = Column(DateTime, nullable=False)
    currency = Column(String(3), nullable=False)
    price = Column(Numeric(18, 2), nullable=False)
    # the service's part of what the visit was paid (or its price, see the marks)
    base = Column(Numeric(18, 2), nullable=False)
    kind = Column(String(8), nullable=False)
    # percent, or the fixed sum per service
    value = Column(Numeric(18, 2), nullable=False)
    amount = Column(Numeric(18, 2), nullable=False)
    # the visit's marks: payment_missing, payment_review, rule_currency
    marks = Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
