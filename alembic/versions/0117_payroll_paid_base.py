"""Payroll counts the payment recorded on the visit (F1.1); saved periods keep the price base.

salary_periods.revenue_basis: 'price' for every period that exists now, 'paid' for new ones.
salary_calculations.warnings: visits counted without a recorded payment or with one under review.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0117_payroll_paid_base'
down_revision = '0099_business_is_demo'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('salary_periods', sa.Column('revenue_basis', sa.String(8), nullable=False, server_default='price'))
    op.create_check_constraint('ck_salary_period_revenue_basis', 'salary_periods',
                               "revenue_basis IN ('price', 'paid')")
    op.add_column('salary_calculations', sa.Column('warnings', postgresql.JSONB(), nullable=True))


def downgrade():
    # without the column a paid-base period would be recounted from prices - refuse instead
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM salary_periods WHERE revenue_basis = 'paid') THEN
            RAISE EXCEPTION 'Salary periods counted from payments exist; plan the rollback before dropping revenue_basis';
        END IF;
    END $$''')
    op.drop_column('salary_calculations', 'warnings')
    op.drop_constraint('ck_salary_period_revenue_basis', 'salary_periods', type_='check')
    op.drop_column('salary_periods', 'revenue_basis')
