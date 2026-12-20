"""Payroll rules and schemes, as in Altegio (F1.2a). The rule definition is validated by
app.schemas.payroll_rules.RuleDefinition; a period keeps a snapshot of it."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB

from app.api.core.clock import utcnow
from app.db.base import Base


class PayrollRule(Base):
    __tablename__ = 'payroll_rules'
    __table_args__ = (
        CheckConstraint('currency IS NULL OR currency COLLATE "C" ~ \'^[A-Z]{3}$\'', name='ck_payroll_rules_currency'),
    )
    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    # the currency of the fixed sums and the base salary; NULL - the rule has only percents
    currency = Column(String(3), nullable=True)
    definition = Column(JSONB, nullable=False)
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class PayrollScheme(Base):
    __tablename__ = 'payroll_schemes'
    __table_args__ = (CheckConstraint("kind IN ('normal', 'planned')", name='ck_payroll_schemes_kind'),)
    id = Column(Integer, primary_key=True)
    business_id = Column(Integer, ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    kind = Column(String(10), nullable=False, default='normal', server_default='normal')
    # normal: the rule; planned (F1.2b): the rule when no criterion is met
    rule_id = Column(Integer, ForeignKey('payroll_rules.id', ondelete='RESTRICT'), nullable=False)
    # planned (F1.2b): [{rule_id, criterion}] from the hardest to the easiest; [] for normal
    steps = Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)


class EmployeePayrollScheme(Base):
    __tablename__ = 'employee_payroll_schemes'
    __table_args__ = (UniqueConstraint('employee_id', 'valid_from', name='uq_employee_payroll_schemes_start'),)
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey('employees.id', ondelete='CASCADE'), nullable=False, index=True)
    scheme_id = Column(Integer, ForeignKey('payroll_schemes.id', ondelete='RESTRICT'), nullable=False)
    valid_from = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    created_by_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
