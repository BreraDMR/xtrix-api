"""Review requests after a visit (D9): the salon's switch and Google link, one request and answer per visit."""
from alembic import op
import sqlalchemy as sa

revision = '0132_visit_reviews'
down_revision = '0131_marketing_consent_events'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('notification_settings', sa.Column('review_requests_enabled', sa.Boolean(), nullable=False,
                                                     server_default='false'))
    op.add_column('notification_settings', sa.Column('google_review_url', sa.String(500), nullable=True))
    op.create_table(
        'visit_reviews',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('client_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('visit_id', sa.Integer(), sa.ForeignKey('visits.id', ondelete='CASCADE'), nullable=False),
        sa.Column('token_digest', sa.String(64), nullable=True),
        sa.Column('rating', sa.SmallInteger(), nullable=True),
        sa.Column('comment', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('answered_at', sa.DateTime(), nullable=True),
        sa.Column('owner_notified_at', sa.DateTime(), nullable=True),
        sa.UniqueConstraint('visit_id', name='uq_visit_reviews_visit_id'),
        sa.UniqueConstraint('token_digest', name='uq_visit_reviews_token_digest'),
        sa.CheckConstraint('rating IS NULL OR rating BETWEEN 1 AND 5', name='ck_visit_reviews_rating'),
    )
    op.create_index('ix_visit_reviews_business_id', 'visit_reviews', ['business_id'])
    op.create_index('ix_visit_reviews_client_id', 'visit_reviews', ['client_id'])


def downgrade():
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM visit_reviews WHERE answered_at IS NOT NULL) THEN
            RAISE EXCEPTION 'Clients have answered review requests; export them before dropping the table';
        END IF;
    END $$''')
    op.drop_table('visit_reviews')
    op.drop_column('notification_settings', 'google_review_url')
    op.drop_column('notification_settings', 'review_requests_enabled')
