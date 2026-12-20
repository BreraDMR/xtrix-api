"""Salons' own texts for client messages (C3)."""
from alembic import op
import sqlalchemy as sa

revision = '0110_message_templates'
down_revision = '0109_business_channel_accounts'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'message_templates',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(50), nullable=False),
        sa.Column('language', sa.String(2), nullable=False),
        sa.Column('subject', sa.String(200), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('business_id', 'kind', 'language', name='uq_message_templates_kind_language'),
    )
    op.create_index('ix_message_templates_business_id', 'message_templates', ['business_id'])


def downgrade():
    # the salon wrote these texts itself; dropping them silently brings the defaults back
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM message_templates) THEN
            RAISE EXCEPTION 'Salons have their own message texts; plan the rollback before dropping message_templates';
        END IF;
    END $$''')
    op.drop_index('ix_message_templates_business_id', table_name='message_templates')
    op.drop_table('message_templates')
