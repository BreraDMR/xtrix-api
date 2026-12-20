"""Planned payroll schemes (F1.2b): criteria -> rule, the first met decides, else the scheme's default rule.

payroll_schemes.steps: [{rule_id, criterion: {metric, scope, above, currency}}], validated by the API; [] for normal.
salary_calculations.rule_applied: which rule the last count took {rule_id, rule_name, step, metric}.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0121_payroll_planned'
down_revision = '0120_payroll_rules'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('payroll_schemes', sa.Column('steps', postgresql.JSONB(), nullable=False,
                                               server_default=sa.text("'[]'::jsonb")))
    op.add_column('salary_calculations', sa.Column('rule_applied', postgresql.JSONB(), nullable=True))


def downgrade():
    # a planned scheme without its criteria would silently become its default rule - refuse instead
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM payroll_schemes WHERE kind = 'planned') THEN
            RAISE EXCEPTION 'Planned payroll schemes exist; plan the rollback before dropping their criteria';
        END IF;
    END $$''')
    op.drop_column('salary_calculations', 'rule_applied')
    op.drop_column('payroll_schemes', 'steps')
