"""The lines of a payroll calculation (F2): one per own service of a completed visit, written again on every recount."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0122_payroll_lines'
down_revision = '0121_payroll_planned'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'salary_calculation_lines',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('salary_calculation_id', sa.Integer(), sa.ForeignKey('salary_calculations.id', ondelete='CASCADE'),
                  nullable=False, index=True),
        sa.Column('visit_id', sa.Integer(), sa.ForeignKey('visits.id', ondelete='SET NULL'), nullable=True),
        sa.Column('visit_item_id', sa.Integer(), nullable=True),
        sa.Column('service_id', sa.Integer(), nullable=True),
        sa.Column('service_name', sa.String(), nullable=True),
        sa.Column('visit_date', sa.DateTime(), nullable=False),
        sa.Column('currency', sa.String(3), nullable=False),
        sa.Column('price', sa.Numeric(18, 2), nullable=False),
        sa.Column('base', sa.Numeric(18, 2), nullable=False),
        sa.Column('kind', sa.String(8), nullable=False),
        sa.Column('value', sa.Numeric(18, 2), nullable=False),
        sa.Column('amount', sa.Numeric(18, 2), nullable=False),
        sa.Column('marks', postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.CheckConstraint("kind IN ('percent', 'fixed')", name='ck_salary_calculation_lines_kind'),
    )


def downgrade():
    # the lines are derived: the next recount writes them again
    op.drop_table('salary_calculation_lines')
