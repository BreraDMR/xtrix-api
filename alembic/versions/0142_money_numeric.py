"""The old money columns from binary FLOAT to NUMERIC (I3d).

Stored values are converted through their exact text form (`double precision::text::numeric`: PostgreSQL
prints the shortest digits that read back as the same float), no rounding to cents: history is not
recalculated, and the downgrade gives back the very same floats. Python keeps reading floats (`Numeric(asdecimal=False)`), so the code and the API
do not change; sums in SQL become exact.
"""
from alembic import op

revision = '0142_money_numeric'
down_revision = '0141_statement_import'
branch_labels = None
depends_on = None

COLUMNS = (
    ('visits', 'price'),
    ('services', 'price'),
    ('expenses', 'amount'),
    ('products', 'price_per_unit'),
    ('transactions', 'amount'),
    ('subscription_plans', 'price'),
    ('employees', 'base_salary'),
    ('salary_adjustments', 'amount'),
    ('salary_payments', 'amount'),
    ('salary_calculations', 'total_revenue'),
    ('salary_calculations', 'commission_amount'),
    ('salary_calculations', 'base_salary'),
    ('salary_calculations', 'total_salary'),
    ('salary_calculations', 'adjustments_total'),
    ('salary_calculations', 'total_with_adjustments'),
    ('salary_calculations', 'paid_amount'),
    ('loyalty_transactions', 'cashback_amount'),
    ('loyalty_transactions', 'cashback_balance_after'),
    ('client_business_relations', 'loyalty_cashback'),
    ('loyalty_levels', 'min_spending'),
    ('loyalty_promotions', 'min_amount'),
)


def _alter(target, via=''):
    tables = {}
    for table, column in COLUMNS:
        tables.setdefault(table, []).append(column)
    for table, columns in tables.items():
        # one rewrite per table
        op.execute(f'ALTER TABLE {table} ' + ', '.join(
            f'ALTER COLUMN {column} TYPE {target} USING {column}{via}::{target}' for column in columns))


def upgrade():
    _alter('numeric', via='::text')


def downgrade():
    _alter('double precision')
