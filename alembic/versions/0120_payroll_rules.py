"""Payroll rules, schemes and dated assignments, as in Altegio (F1.2a, Damir's decision 06.12).

payroll_rules: a rule of one salon - the definition (services percent or fixed sum, own values for categories
and services, base salary) as JSON, validated by the API; currency for the sums.
payroll_schemes: normal (one rule) for now; planned schemes come in F1.2b.
employee_payroll_schemes: an employee is on a scheme from a date.
salary_periods.scheme_id / rule_snapshot: what a period was counted by; NULL - the employee's percent + base.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0120_payroll_rules'
down_revision = '0119_payroll_tips'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'payroll_rules',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('currency', sa.String(3), nullable=True),
        sa.Column('definition', postgresql.JSONB(), nullable=False),
        sa.Column('archived_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint('currency IS NULL OR currency COLLATE "C" ~ \'^[A-Z]{3}$\'', name='ck_payroll_rules_currency'),
    )
    op.create_table(
        'payroll_schemes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False, server_default='normal'),
        sa.Column('rule_id', sa.Integer(), sa.ForeignKey('payroll_rules.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('archived_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('normal', 'planned')", name='ck_payroll_schemes_kind'),
    )
    op.create_table(
        'employee_payroll_schemes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('employees.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('scheme_id', sa.Integer(), sa.ForeignKey('payroll_schemes.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('valid_from', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.UniqueConstraint('employee_id', 'valid_from', name='uq_employee_payroll_schemes_start'),
    )
    op.add_column('salary_periods', sa.Column('scheme_id', sa.Integer(),
                                              sa.ForeignKey('payroll_schemes.id', ondelete='RESTRICT'), nullable=True))
    op.add_column('salary_periods', sa.Column('rule_snapshot', postgresql.JSONB(), nullable=True))


def downgrade():
    # a period counted by a rule would be recounted by the employee's percent - refuse instead
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM salary_periods WHERE rule_snapshot IS NOT NULL) THEN
            RAISE EXCEPTION 'Salary periods counted by payroll rules exist; plan the rollback before dropping the rules';
        END IF;
    END $$''')
    op.drop_column('salary_periods', 'rule_snapshot')
    op.drop_column('salary_periods', 'scheme_id')
    op.drop_table('employee_payroll_schemes')
    op.drop_table('payroll_schemes')
    op.drop_table('payroll_rules')
