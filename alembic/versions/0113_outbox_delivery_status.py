"""Delivery reports on outbox rows (C7): delivered or not, after the provider accepted the message."""
from alembic import op
import sqlalchemy as sa

revision = '0113_outbox_delivery_status'
down_revision = '0112_conversations'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('notification_outbox', sa.Column('delivery_status', sa.String(16), nullable=True))
    op.add_column('notification_outbox', sa.Column('delivered_at', sa.DateTime(), nullable=True))


def downgrade():
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM notification_outbox WHERE delivery_status IS NOT NULL) THEN
            RAISE EXCEPTION 'Outbox rows have delivery reports; plan the rollback before dropping them';
        END IF;
    END $$''')
    op.drop_column('notification_outbox', 'delivered_at')
    op.drop_column('notification_outbox', 'delivery_status')
