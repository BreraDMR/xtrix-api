"""Material norms per service (R6): which products a service uses up and how much; completing a visit writes them off.

service_materials: one row per service and product. Write-offs are product_usages rows with source 'norm'.
"""
from alembic import op
import sqlalchemy as sa

revision = '0151_service_materials'
down_revision = '0150_cancel_window'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'service_materials',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('service_id', sa.Integer(), sa.ForeignKey('services.id', ondelete='CASCADE'), nullable=False),
        sa.Column('product_id', sa.Integer(), sa.ForeignKey('products.id', ondelete='CASCADE'), nullable=False),
        sa.Column('quantity', sa.Numeric(12, 3), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text("timezone('UTC', now())")),
        sa.UniqueConstraint('service_id', 'product_id', name='uq_service_materials_product'),
        sa.CheckConstraint('quantity > 0', name='ck_service_materials_quantity'),
    )
    op.create_index('ix_service_materials_business_id', 'service_materials', ['business_id'])
    op.create_index('ix_service_materials_service_id', 'service_materials', ['service_id'])
    op.create_index('ix_service_materials_product_id', 'service_materials', ['product_id'])


def downgrade():
    # salons' norms would be lost silently - refuse; the write-offs they made stay as product usages anyway
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM service_materials) THEN
            RAISE EXCEPTION 'Services have material norms; plan the rollback before dropping them';
        END IF;
    END $$''')
    op.drop_table('service_materials')
