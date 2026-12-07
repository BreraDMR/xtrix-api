"""WhatsApp templates of a salon's Twilio account (C6): business_channel_accounts.options, not secret.

options: {"whatsapp_templates": {kind: {"content_sid": "HX...", "variables": [value names in order]}}}.
Numbered 0125 to keep clear of the payroll chain (0117-0124); at merge it goes after the open chain like the rest.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0125_whatsapp_templates'
down_revision = '0113_outbox_delivery_status'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('business_channel_accounts', sa.Column('options', postgresql.JSONB(), nullable=True))


def downgrade():
    # the mapping lives only here; dropping it would silently stop the reminders outside the window
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM business_channel_accounts WHERE options IS NOT NULL) THEN
            RAISE EXCEPTION 'WhatsApp templates are set; plan the rollback before dropping them';
        END IF;
    END $$''')
    op.drop_column('business_channel_accounts', 'options')
