"""Product sales (I4b): a sale writes stock off a location and its money lands on an account."""
from alembic import op
import sqlalchemy as sa

revision = '0144_product_sales'
down_revision = '0143_stock_locations'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'product_sales',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('product_id', sa.Integer(), sa.ForeignKey('products.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('location_id', sa.Integer(), sa.ForeignKey('stock_locations.id', ondelete='SET NULL'), nullable=True),
        sa.Column('client_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='SET NULL'), nullable=True),
        sa.Column('visit_id', sa.Integer(), sa.ForeignKey('visits.id', ondelete='SET NULL'), nullable=True),
        sa.Column('quantity', sa.Numeric(14, 3), nullable=False),
        sa.Column('unit_price', sa.Numeric(14, 2), nullable=False),
        sa.Column('total', sa.Numeric(14, 2), nullable=False),
        sa.Column('currency', sa.String(3), nullable=False),
        sa.Column('payment_method', sa.String(10), nullable=False),
        sa.Column('note', sa.String(300), nullable=True),
        sa.Column('client_request_id', sa.String(64), nullable=True),
        sa.Column('sold_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('sold_at', sa.DateTime(), nullable=False),
        sa.Column('voided_at', sa.DateTime(), nullable=True),
        sa.Column('void_reason', sa.String(300), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
        sa.CheckConstraint('quantity > 0', name='ck_product_sales_quantity'),
        sa.CheckConstraint('unit_price >= 0 AND total >= 0', name='ck_product_sales_money'),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name='ck_product_sales_currency'),
        sa.CheckConstraint("payment_method IN ('cash', 'card', 'transfer', 'other')", name='ck_product_sales_method'),
        sa.UniqueConstraint('business_id', 'client_request_id', name='uq_product_sales_request'),
    )
    op.create_index('ix_product_sales_business_sold_at', 'product_sales', ['business_id', 'sold_at'])
    op.drop_constraint('ck_stock_movements_kind', 'stock_movements', type_='check')
    op.create_check_constraint('ck_stock_movements_kind', 'stock_movements',
                               "kind IN ('receipt', 'transfer', 'count', 'sale', 'return')")


def downgrade():
    op.execute('LOCK TABLE product_sales, stock_movements IN ACCESS EXCLUSIVE MODE')
    if op.get_bind().execute(sa.text('SELECT 1 FROM product_sales LIMIT 1')).first():
        raise RuntimeError('Product sales exist and would be lost without 0144; export them first')
    op.drop_constraint('ck_stock_movements_kind', 'stock_movements', type_='check')
    op.create_check_constraint('ck_stock_movements_kind', 'stock_movements', "kind IN ('receipt', 'transfer', 'count')")
    op.drop_table('product_sales')
