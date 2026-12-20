"""Payroll counts the payment recorded on the visit (F1.1); saved periods keep the price base.

salary_periods.revenue_basis: 'price' for every period that exists now, 'paid' for new ones.
salary_calculations.warnings: visits counted without a recorded payment or with one under review.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0117_payroll_paid_base'
down_revision = '0116_client_field_flags'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('salary_periods', sa.Column('revenue_basis', sa.String(8), nullable=False, server_default='price'))
    op.create_check_constraint('ck_salary_period_revenue_basis', 'salary_periods',
                               "revenue_basis IN ('price', 'paid')")
    op.add_column('salary_calculations', sa.Column('warnings', postgresql.JSONB(), nullable=True))


def downgrade():
    # saved calculations keep their amounts; the old code just recounts a period from prices again
    op.drop_column('salary_calculations', 'warnings')
    op.drop_constraint('ck_salary_period_revenue_basis', 'salary_periods', type_='check')
    op.drop_column('salary_periods', 'revenue_basis')
