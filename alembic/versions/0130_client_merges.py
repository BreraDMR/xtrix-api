"""Merging duplicate clients (D5): the journal of each merge, for undo."""
from alembic import op
import sqlalchemy as sa

revision = '0130_client_merges'
down_revision = '0129_campaign_audience_filters'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'client_merges',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('keep_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='SET NULL'), nullable=True),
        sa.Column('merge_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='SET NULL'), nullable=True),
        sa.Column('journal', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('undone_at', sa.DateTime(), nullable=True),
        sa.Column('undone_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
    )
    op.create_index('ix_client_merges_business_id', 'client_merges', ['business_id'])


def downgrade():
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM client_merges WHERE undone_at IS NULL) THEN
            RAISE EXCEPTION 'Merges can still be undone; plan the rollback before dropping their journal';
        END IF;
    END $$''')
    op.drop_table('client_merges')
