"""Draft and accrued payroll calculations (F3a, as Altegio's settlements).

A new calculation is a draft; "accrue" keeps the total and the lines as accrued. Existing calculations with any
payment count as accrued (they were final), the others stay drafts.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0123_payroll_accrual'
down_revision = '0122_payroll_lines'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('salary_calculations', sa.Column('status', sa.String(10), nullable=False, server_default='draft'))
    op.add_column('salary_calculations', sa.Column('accrued_at', sa.DateTime(), nullable=True))
    op.add_column('salary_calculations', sa.Column('accrued_by_id', sa.Integer(),
                                                   sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True))
    op.add_column('salary_calculations', sa.Column('accrued_total', sa.Numeric(18, 2), nullable=True))
    op.add_column('salary_calculations', sa.Column('accrued_lines', postgresql.JSONB(), nullable=True))
    op.create_check_constraint('ck_salary_calculations_status', 'salary_calculations', "status IN ('draft', 'accrued')")
    op.execute('''UPDATE salary_calculations SET status = 'accrued', accrued_at = COALESCE(paid_at, calculated_at),
                  accrued_total = total_with_adjustments_exact
                  WHERE COALESCE(paid_amount_exact, 0) > 0 OR paid_amount > 0 OR payment_status <> 'unpaid' ''')


def downgrade():
    # an accrual made here would silently become recountable - refuse instead
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM salary_calculations WHERE accrued_lines IS NOT NULL) THEN
            RAISE EXCEPTION 'Accrued payroll calculations exist; plan the rollback before dropping the accrual';
        END IF;
    END $$''')
    op.drop_constraint('ck_salary_calculations_status', 'salary_calculations', type_='check')
    for column in ('accrued_lines', 'accrued_total', 'accrued_by_id', 'accrued_at', 'status'):
        op.drop_column('salary_calculations', column)
