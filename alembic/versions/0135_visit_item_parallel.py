"""Items of a visit that run at the same time ("four hands", H4)."""
from alembic import op
import sqlalchemy as sa

revision = '0135_visit_item_parallel'
down_revision = '0134_calendar_feeds'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('visit_items', sa.Column('parallel', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    # the stored times stay as they are; only the flag that explains them goes
    op.drop_column('visit_items', 'parallel')
