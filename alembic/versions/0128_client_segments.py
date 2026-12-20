"""Saved client segments (D3): named filter sets of the client list, per salon."""
from alembic import op
import sqlalchemy as sa

revision = '0128_client_segments'
down_revision = '0127_client_tag_colors'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'client_segments',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('name_key', sa.String(80), nullable=False),
        sa.Column('filters', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('business_id', 'name_key', name='uq_client_segments_business_name'),
    )
    op.create_index('ix_client_segments_business_id', 'client_segments', ['business_id'])


def downgrade():
    # saved filter sets only; the clients they describe are untouched
    op.drop_table('client_segments')
