"""Tips on the visit and the master's part of them in payroll (F1.1, Damir's decision 06.12).

visits.tip_amount: the tip, in the visit's currency; NULL - no tip.
businesses.tips_enabled (off by default) and businesses.payroll_tips_share (the master's part, %).
salary_periods.tips_share: the part when the period was first counted; NULL - tips were off, none are counted.
"""
from alembic import op
import sqlalchemy as sa

revision = '0119_payroll_tips'
down_revision = '0118_payroll_materials'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('visits', sa.Column('tip_amount', sa.Numeric(18, 2), nullable=True))
    op.create_check_constraint('ck_visits_tip_amount', 'visits', 'tip_amount BETWEEN 0 AND 100000000')
    op.add_column('businesses', sa.Column('tips_enabled', sa.Boolean(), nullable=False, server_default='false'))
    op.add_column('businesses', sa.Column('payroll_tips_share', sa.Numeric(5, 2), nullable=False, server_default='100'))
    op.create_check_constraint('ck_businesses_payroll_tips_share', 'businesses', 'payroll_tips_share BETWEEN 0 AND 100')
    op.add_column('salary_periods', sa.Column('tips_share', sa.Numeric(5, 2), nullable=True))
    op.create_check_constraint('ck_salary_period_tips_share', 'salary_periods', 'tips_share BETWEEN 0 AND 100')


def downgrade():
    # tips already entered or counted would be lost silently - refuse instead
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM visits WHERE tip_amount IS NOT NULL)
           OR EXISTS (SELECT 1 FROM salary_periods WHERE tips_share IS NOT NULL) THEN
            RAISE EXCEPTION 'Tips are recorded or counted in payroll; plan the rollback before dropping them';
        END IF;
    END $$''')
    op.drop_constraint('ck_salary_period_tips_share', 'salary_periods', type_='check')
    op.drop_column('salary_periods', 'tips_share')
    op.drop_constraint('ck_businesses_payroll_tips_share', 'businesses', type_='check')
    op.drop_column('businesses', 'payroll_tips_share')
    op.drop_column('businesses', 'tips_enabled')
    op.drop_constraint('ck_visits_tip_amount', 'visits', type_='check')
    op.drop_column('visits', 'tip_amount')
