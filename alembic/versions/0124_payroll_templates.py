"""Bonus and deduction templates per salon (F3b, as Altegio's)."""
from alembic import op
import sqlalchemy as sa

revision = '0124_payroll_templates'
down_revision = '0123_payroll_accrual'
branch_labels = None
depends_on = None

TYPES = "('bonus', 'penalty', 'overtime', 'allowance', 'deduction')"


def upgrade():
    op.create_table(
        'salary_adjustment_templates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('type', sa.String(12), nullable=False),
        sa.Column('amount', sa.Numeric(18, 2), nullable=False),
        sa.Column('currency', sa.String(3), nullable=True),
        sa.Column('archived_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(f'type IN {TYPES}', name='ck_salary_adjustment_templates_type'),
        sa.CheckConstraint('amount >= 0', name='ck_salary_adjustment_templates_amount'),
    )


def downgrade():
    # only defaults for a form - nothing counted depends on them
    op.drop_table('salary_adjustment_templates')
