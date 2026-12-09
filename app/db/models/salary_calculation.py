from sqlalchemy import CheckConstraint, Numeric, UniqueConstraint, Column, DateTime, Integer, ForeignKey, Boolean, Text, String
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import JSONB
from app.db.base import Base
from app.db.types import LegacyMoney
from app.api.core.clock import utcnow
class SalaryCalculation(Base):
    __tablename__ = "salary_calculations"
    __table_args__ = (CheckConstraint("status IN ('draft', 'accrued')", name='ck_salary_calculations_status'), CheckConstraint('(currency IS NULL AND total_revenue_exact IS NULL AND commission_amount_exact IS NULL AND base_salary_exact IS NULL AND total_salary_exact IS NULL AND adjustments_total_exact IS NULL AND total_with_adjustments_exact IS NULL AND paid_amount_exact IS NULL AND business_id_snapshot IS NULL AND salary_period_id IS NULL) OR (currency IS NOT NULL AND currency COLLATE "C" ~ \'^[A-Z]{3}$\'  AND total_revenue_exact IS NOT NULL AND total_revenue_exact BETWEEN 0 AND 9999999999999999.99 AND commission_amount_exact IS NOT NULL AND commission_amount_exact BETWEEN 0 AND 9999999999999999.99 AND base_salary_exact IS NOT NULL AND base_salary_exact BETWEEN 0 AND 9999999999999999.99 AND total_salary_exact IS NOT NULL AND total_salary_exact BETWEEN 0 AND 9999999999999999.99 AND adjustments_total_exact IS NOT NULL AND adjustments_total_exact BETWEEN -9999999999999999.99 AND 9999999999999999.99 AND total_with_adjustments_exact IS NOT NULL AND total_with_adjustments_exact BETWEEN 0 AND 9999999999999999.99 AND paid_amount_exact IS NOT NULL AND paid_amount_exact BETWEEN 0 AND 9999999999999999.99 AND business_id_snapshot IS NOT NULL AND salary_period_id IS NOT NULL AND total_salary_exact = commission_amount_exact + base_salary_exact AND total_with_adjustments_exact = total_salary_exact + adjustments_total_exact AND paid_amount_exact <= total_with_adjustments_exact)', name='ck_salary_calculation_snapshot'), UniqueConstraint('salary_period_id', 'currency', name='uq_salary_calculation_period_currency'))
    salary_period_id = Column(Integer, ForeignKey('salary_periods.id', ondelete='RESTRICT'), nullable=True)
    salary_period = relationship('SalaryPeriod', lazy='select')
    currency = Column(String(3), nullable=True)
    business_id_snapshot = Column(Integer(), ForeignKey('businesses.id', ondelete='RESTRICT'), nullable=True)
    total_revenue_exact = Column(Numeric(18, 2), nullable=True)
    commission_amount_exact = Column(Numeric(18, 2), nullable=True)
    base_salary_exact = Column(Numeric(18, 2), nullable=True)
    total_salary_exact = Column(Numeric(18, 2), nullable=True)
    adjustments_total_exact = Column(Numeric(18, 2), nullable=True)
    total_with_adjustments_exact = Column(Numeric(18, 2), nullable=True)
    paid_amount_exact = Column(Numeric(18, 2), nullable=True)
    id = Column(Integer, primary_key=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)  
    period_start = Column(DateTime, nullable=False, index=True)
    period_end = Column(DateTime, nullable=False, index=True)
    total_visits = Column(Integer, default=0, nullable=False)  
    completed_visits = Column(Integer, default=0, nullable=False)  
    cancelled_visits = Column(Integer, default=0, nullable=False)  
    total_revenue = Column(LegacyMoney, default=0.0, nullable=False)  
    commission_amount = Column(LegacyMoney, default=0.0, nullable=False)  
    base_salary = Column(LegacyMoney, default=0.0, nullable=False)  
    total_salary = Column(LegacyMoney, default=0.0, nullable=False)  
    adjustments_total = Column(LegacyMoney, default=0.0, nullable=False)  
    total_with_adjustments = Column(LegacyMoney, default=0.0, nullable=False)  
    paid_amount = Column(LegacyMoney, default=0.0, nullable=False)  
    payment_status = Column(String, default="unpaid", nullable=False, index=True)  
    is_paid = Column(Boolean, default=False, nullable=False, index=True)  
    paid_at = Column(DateTime, nullable=True, index=True)  
    notes = Column(Text, nullable=True)  
    # visits counted without a recorded payment (price after discounts) or whose payment needs review
    warnings = Column(JSONB, nullable=True)
    # F1.2b: the rule the last count took {rule_id, rule_name, step, metric}; NULL - the employee's percent
    rule_applied = Column(JSONB, nullable=True)
    # F3a: draft until accrued; the accrual keeps the total and the lines [{visit_id, visit_item_id, amount}]
    status = Column(String(10), nullable=False, default='draft', server_default='draft')
    accrued_at = Column(DateTime, nullable=True)
    accrued_by_id = Column(Integer, nullable=True)  # the user id; no FK, see migration 0123
    accrued_total = Column(Numeric(18, 2), nullable=True)
    accrued_lines = Column(JSONB, nullable=True)
    calculated_at = Column(DateTime, default=utcnow, nullable=False, index=True)
    calculated_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)  
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)
    employee = relationship("Employee", foreign_keys=[employee_id], lazy="select", backref="salary_calculations")
    calculated_by = relationship("User", foreign_keys=[calculated_by_id], lazy="select")
