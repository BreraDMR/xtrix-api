"""Salon resources and the services that use them (H5)."""
from alembic import op
import sqlalchemy as sa

revision = '0136_resources'
down_revision = '0135_visit_item_parallel'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'resources',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('archived_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint('quantity >= 1', name='ck_resources_quantity'),
    )
    op.create_index('ix_resources_business_id', 'resources', ['business_id'])
    op.create_table(
        'service_resources',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('service_id', sa.Integer(), sa.ForeignKey('services.id', ondelete='CASCADE'), nullable=False),
        sa.Column('resource_id', sa.Integer(), sa.ForeignKey('resources.id', ondelete='CASCADE'), nullable=False),
        sa.UniqueConstraint('service_id', 'resource_id', name='uq_service_resources_pair'),
    )
    op.create_index('ix_service_resources_service_id', 'service_resources', ['service_id'])
    op.create_index('ix_service_resources_resource_id', 'service_resources', ['resource_id'])


def downgrade():
    # visits keep their times; only the limits go
    op.drop_table('service_resources')
    op.drop_table('resources')
