"""Recurring visits (H1): the series and each visit's link to it."""
from alembic import op
import sqlalchemy as sa

revision = '0133_visit_series'
down_revision = '0132_visit_reviews'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'visit_series',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('every', sa.String(8), nullable=False),
        sa.Column('interval', sa.Integer(), nullable=False),
        sa.Column('count', sa.Integer(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_visit_series_business_id', 'visit_series', ['business_id'])
    op.add_column('visits', sa.Column('series_id', sa.Integer(),
                                      sa.ForeignKey('visit_series.id', ondelete='SET NULL'), nullable=True))
    op.create_index('ix_visits_series_id', 'visits', ['series_id'])


def downgrade():
    # the visits themselves stay; only the link between them goes
    op.drop_index('ix_visits_series_id', table_name='visits')
    op.drop_column('visits', 'series_id')
    op.drop_table('visit_series')
