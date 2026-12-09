"""A salon may share client cards with the other salons of its owner that share too (N3)."""
from alembic import op
import sqlalchemy as sa

revision = '0106_business_share_clients'
down_revision = '0105_owner_salons'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('businesses', sa.Column('share_clients', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    # cards already brought over stay where they are; only the switch goes, so nothing is lost
    op.drop_column('businesses', 'share_clients')
