"""Marketing consent journal (D6): every opt-in and opt-out; today's consents are carried over as their events."""
from alembic import op
import sqlalchemy as sa

revision = '0131_marketing_consent_events'
down_revision = '0130_client_merges'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'marketing_consent_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('client_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('channel', sa.String(20), nullable=False),
        sa.Column('action', sa.String(16), nullable=False),
        sa.Column('source', sa.String(32), nullable=False),
        sa.Column('source_ref', sa.String(64), nullable=True),
        sa.Column('wording', sa.String(64), nullable=True),
        sa.Column('campaign_id', sa.Integer(), sa.ForeignKey('campaigns.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_marketing_consent_events_business_id', 'marketing_consent_events', ['business_id'])
    op.create_index('ix_marketing_consent_events_client_id', 'marketing_consent_events', ['client_id'])
    op.create_index('ix_marketing_consent_events_created_at', 'marketing_consent_events', ['created_at'])
    # what is known today: the last opt-in and, if any, the opt-out after it (wording unknown for old rows)
    op.execute('''INSERT INTO marketing_consent_events
        (business_id, client_id, channel, action, source, source_ref, wording, campaign_id, created_at)
        SELECT business_id, client_id, channel, 'subscribed', source, source_ref, NULL, NULL, subscribed_at
        FROM marketing_consents''')
    op.execute('''INSERT INTO marketing_consent_events
        (business_id, client_id, channel, action, source, source_ref, wording, campaign_id, created_at)
        SELECT business_id, client_id, channel, 'unsubscribed', COALESCE(revoked_source, 'unknown'), NULL, NULL,
               revoked_campaign_id, revoked_at
        FROM marketing_consents WHERE revoked_at IS NOT NULL''')


def downgrade():
    # the current state stays in marketing_consents; only the history goes
    op.drop_table('marketing_consent_events')
