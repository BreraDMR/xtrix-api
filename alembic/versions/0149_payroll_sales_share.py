"""The master's part of product sales in payroll (R1, Damir's decision 22.12: a salon setting, 0 % by default).

businesses.payroll_sales_share: the master's part of a product sale, %; 0 - sales are not paid.
salary_periods.sales_share: the part when the period was first counted; NULL - counted before this, no sales.
product_sales.specialist_id: the master the sale counts for; NULL - nobody (the owner sold it, say).
"""
from alembic import op
import sqlalchemy as sa

revision = '0149_payroll_sales_share'
down_revision = '0148_referrals'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('businesses', sa.Column('payroll_sales_share', sa.Numeric(5, 2), nullable=False, server_default='0'))
    op.create_check_constraint('ck_businesses_payroll_sales_share', 'businesses',
                               'payroll_sales_share BETWEEN 0 AND 100')
    op.add_column('salary_periods', sa.Column('sales_share', sa.Numeric(5, 2), nullable=True))
    op.create_check_constraint('ck_salary_period_sales_share', 'salary_periods', 'sales_share BETWEEN 0 AND 100')
    op.add_column('product_sales', sa.Column(
        'specialist_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True))
    op.create_index('ix_product_sales_business_specialist', 'product_sales', ['business_id', 'specialist_id'])


def downgrade():
    # a paid part of sales or sales credited to masters would be lost silently - refuse instead
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM salary_periods WHERE sales_share > 0)
           OR EXISTS (SELECT 1 FROM product_sales WHERE specialist_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Product sales are credited to masters or paid in payroll; plan the rollback before dropping them';
        END IF;
    END $$''')
    op.drop_index('ix_product_sales_business_specialist', table_name='product_sales')
    op.drop_column('product_sales', 'specialist_id')
    op.drop_constraint('ck_salary_period_sales_share', 'salary_periods', type_='check')
    op.drop_column('salary_periods', 'sales_share')
    op.drop_constraint('ck_businesses_payroll_sales_share', 'businesses', type_='check')
    op.drop_column('businesses', 'payroll_sales_share')
