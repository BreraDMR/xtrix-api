"""One immutable salary policy snapshot shared by all currency calculations."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from app.api.core.clock import utcnow
from app.db.base import Base


class SalaryPeriod(Base):
    __tablename__ = 'salary_periods'
    __table_args__ = (
        UniqueConstraint('business_id', 'employee_id', 'period_start', 'period_end', name='uq_salary_period_scope'),
        CheckConstraint('period_end > period_start', name='ck_salary_period_dates'),
        CheckConstraint('base_salary_exact BETWEEN 0 AND 9999999999999999.99 AND ((base_salary_currency IS NULL AND base_salary_exact = 0) OR (base_salary_currency IS NOT NULL AND base_salary_currency COLLATE "C" ~ \'^[A-Z]{3}$\'))', name='ck_salary_period_base'),
        CheckConstraint('commission_percentage BETWEEN 0 AND 100', name='ck_salary_period_commission'),
        CheckConstraint("revenue_basis IN ('price', 'paid')", name='ck_salary_period_revenue_basis'),
        CheckConstraint("materials_mode IN ('none', 'full', 'commission')", name='ck_salary_period_materials_mode'),
        CheckConstraint('tips_share BETWEEN 0 AND 100', name='ck_salary_period_tips_share'),
        CheckConstraint('sales_share BETWEEN 0 AND 100', name='ck_salary_period_sales_share'),
    )
    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey('businesses.id', ondelete='RESTRICT'), nullable=False)
    employee_id = Column(Integer, ForeignKey('employees.id', ondelete='RESTRICT'), nullable=False)
    period_start = Column(DateTime, nullable=False)
    period_end = Column(DateTime, nullable=False)
    base_salary_currency = Column(String(3), nullable=True)
    base_salary_exact = Column(Numeric(18, 2), nullable=False)
    commission_percentage = Column(Numeric(), nullable=False)
    # what the commission counts (F1.1): 'paid' - the payment recorded on the visit, 'price' - the
    # service prices, as before 06.12.2026; a saved period keeps its own so history is not recounted
    revenue_basis = Column(String(8), nullable=False, default='paid', server_default='price')
    # the salon's materials rule when the period was first counted
    materials_mode = Column(String(12), nullable=False, default='none', server_default='none')
    # the salon's tips part when the period was first counted; NULL - tips were off, none are counted
    tips_share = Column(Numeric(5, 2), nullable=True)
    # the salon's part of product sales when the period was first counted (R1); NULL - counted before, no sales
    sales_share = Column(Numeric(5, 2), nullable=True)
    # F1.2a: the scheme and a snapshot of its rule when the period was first counted;
    # NULL - counted by the employee's percent + base, as before
    scheme_id = Column(Integer, ForeignKey('payroll_schemes.id', ondelete='RESTRICT'), nullable=True)
    rule_snapshot = Column(JSONB, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    created_by_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
