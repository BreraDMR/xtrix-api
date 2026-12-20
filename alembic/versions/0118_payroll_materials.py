"""Products carry a currency; payroll deducts materials by the salon's setting (F1.1).

products.currency: the salon's currency for every product that exists (its price was always meant in it).
businesses.payroll_materials_mode and salary_periods.materials_mode: none | full | commission.
"""
from alembic import op
import sqlalchemy as sa

revision = '0118_payroll_materials'
down_revision = '0117_payroll_paid_base'
branch_labels = None
depends_on = None

MODES = "('none', 'full', 'commission')"


def upgrade():
    op.add_column('products', sa.Column('currency', sa.String(3), nullable=True))
    op.execute('''UPDATE products SET currency = CASE
        WHEN upper(b.currency) COLLATE "C" ~ '^[A-Z]{3}$' THEN upper(b.currency) ELSE 'EUR' END
        FROM businesses b WHERE b.id = products.business_id''')
    op.alter_column('products', 'currency', nullable=False)
    op.create_check_constraint('ck_products_currency', 'products', 'currency COLLATE "C" ~ \'^[A-Z]{3}$\'')
    op.add_column('businesses', sa.Column('payroll_materials_mode', sa.String(12), nullable=False,
                                          server_default='none'))
    op.create_check_constraint('ck_businesses_payroll_materials_mode', 'businesses',
                               f'payroll_materials_mode IN {MODES}')
    op.add_column('salary_periods', sa.Column('materials_mode', sa.String(12), nullable=False, server_default='none'))
    op.create_check_constraint('ck_salary_period_materials_mode', 'salary_periods', f'materials_mode IN {MODES}')


def downgrade():
    # a period counted with materials would be recounted without them - refuse instead
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM salary_periods WHERE materials_mode <> 'none') THEN
            RAISE EXCEPTION 'Salary periods with materials deducted exist; plan the rollback before dropping materials_mode';
        END IF;
    END $$''')
    op.drop_constraint('ck_salary_period_materials_mode', 'salary_periods', type_='check')
    op.drop_column('salary_periods', 'materials_mode')
    op.drop_constraint('ck_businesses_payroll_materials_mode', 'businesses', type_='check')
    op.drop_column('businesses', 'payroll_materials_mode')
    op.drop_constraint('ck_products_currency', 'products', type_='check')
    op.drop_column('products', 'currency')
