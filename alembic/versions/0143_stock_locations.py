"""Stock locations, their stock levels and the stock journal (I4a)."""
from alembic import op
import sqlalchemy as sa

revision = '0143_stock_locations'
down_revision = '0142_money_numeric'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'stock_locations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(60), nullable=False),
        sa.Column('archived_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_stock_locations_business_id', 'stock_locations', ['business_id'])
    op.create_table(
        'stock_levels',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('location_id', sa.Integer(), sa.ForeignKey('stock_locations.id', ondelete='CASCADE'), nullable=False),
        sa.Column('product_id', sa.Integer(), sa.ForeignKey('products.id', ondelete='CASCADE'), nullable=False),
        sa.Column('quantity', sa.Numeric(14, 3), nullable=False, server_default='0'),
        sa.UniqueConstraint('location_id', 'product_id', name='uq_stock_levels_location_product'),
        sa.CheckConstraint('quantity >= 0', name='ck_stock_levels_quantity'),
    )
    op.create_index('ix_stock_levels_product_id', 'stock_levels', ['product_id'])
    op.create_table(
        'stock_movements',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('product_id', sa.Integer(), sa.ForeignKey('products.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('from_location_id', sa.Integer(), sa.ForeignKey('stock_locations.id', ondelete='SET NULL'), nullable=True),
        sa.Column('to_location_id', sa.Integer(), sa.ForeignKey('stock_locations.id', ondelete='SET NULL'), nullable=True),
        sa.Column('quantity', sa.Numeric(14, 3), nullable=False),
        sa.Column('unit_cost', sa.Numeric(14, 2), nullable=True),
        sa.Column('currency', sa.String(3), nullable=True),
        sa.Column('supplier', sa.String(120), nullable=True),
        sa.Column('note', sa.String(300), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('occurred_at', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
        sa.CheckConstraint("kind IN ('receipt', 'transfer', 'count')", name='ck_stock_movements_kind'),
        sa.CheckConstraint('quantity <> 0', name='ck_stock_movements_quantity'),
    )
    op.create_index('ix_stock_movements_business_id', 'stock_movements', ['business_id'])
    op.create_index('ix_stock_movements_product_id', 'stock_movements', ['product_id'])


def downgrade():
    op.execute('LOCK TABLE stock_levels, stock_movements IN ACCESS EXCLUSIVE MODE')
    bind = op.get_bind()
    if (bind.execute(sa.text('SELECT 1 FROM stock_movements LIMIT 1')).first()
            or bind.execute(sa.text('SELECT 1 FROM stock_levels WHERE quantity <> 0 LIMIT 1')).first()):
        raise RuntimeError('Stock journal or stock on extra locations exists and would be lost without 0143; export it first')
    op.drop_table('stock_movements')
    op.drop_table('stock_levels')
    op.drop_table('stock_locations')
