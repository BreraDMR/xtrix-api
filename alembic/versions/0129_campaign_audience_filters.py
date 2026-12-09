"""Campaigns to a client segment (D4): the audience as the client list's filters."""
from alembic import op
import sqlalchemy as sa

revision = '0129_campaign_audience_filters'
down_revision = '0128_client_segments'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('campaigns', sa.Column('audience_filters', sa.JSON(), nullable=True))


def downgrade():
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM campaigns WHERE segment_kind = 'client_filters') THEN
            RAISE EXCEPTION 'Campaigns are addressed to client segments; plan the rollback before dropping them';
        END IF;
    END $$''')
    op.drop_column('campaigns', 'audience_filters')
