"""A demo / load-test salon is flagged, so statistics and billing can leave it out."""
from alembic import op
import sqlalchemy as sa

revision = '0099_business_is_demo'
down_revision = '0098_business_features'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('businesses', sa.Column('is_demo', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    # the flag has no older home - refuse rather than make a demo salon look real
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM businesses WHERE is_demo) THEN
            RAISE EXCEPTION 'Demo salons exist; remove them or plan the rollback before dropping businesses.is_demo';
        END IF;
    END $$''')
    op.drop_column('businesses', 'is_demo')
