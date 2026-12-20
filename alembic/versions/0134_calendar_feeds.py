"""Specialists' secret calendar links (H2)."""
from alembic import op
import sqlalchemy as sa

revision = '0134_calendar_feeds'
down_revision = '0133_visit_series'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'calendar_feeds',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('token_digest', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('user_id', name='uq_calendar_feeds_user_id'),
        sa.UniqueConstraint('token_digest', name='uq_calendar_feeds_token_digest'),
    )


def downgrade():
    # the links stop working; nothing else depends on them
    op.drop_table('calendar_feeds')
