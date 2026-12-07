"""Client tags (D2): the salon's colour per tag; the tags stay in the client card."""
from alembic import op
import sqlalchemy as sa

revision = '0127_client_tag_colors'
down_revision = '0116_client_field_flags'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'client_tag_colors',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(40), nullable=False),
        sa.Column('name_key', sa.String(40), nullable=False),
        sa.Column('color', sa.String(16), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('business_id', 'name_key', name='uq_client_tag_colors_business_name'),
    )
    op.create_index('ix_client_tag_colors_business_id', 'client_tag_colors', ['business_id'])


def downgrade():
    # colours only: the tags themselves stay on the client cards
    op.drop_table('client_tag_colors')
