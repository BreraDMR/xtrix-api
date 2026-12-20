"""The AI administrator in the salon's chats (C10, first slice).

businesses.ai_admin_mode: suggest (the staff send what the AI wrote) or auto (the AI sends).
conversations.ai_paused: a staff member took the conversation over; ai_pending_since: a client's message waits for the AI.
"""
from alembic import op
import sqlalchemy as sa

revision = '0126_ai_admin'
down_revision = '0125_whatsapp_templates'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('businesses', sa.Column('ai_admin_mode', sa.String(8), nullable=False, server_default='suggest'))
    op.create_check_constraint('ck_businesses_ai_admin_mode', 'businesses', "ai_admin_mode IN ('suggest', 'auto')")
    op.add_column('conversations', sa.Column('ai_paused', sa.Boolean(), nullable=False, server_default='false'))
    op.add_column('conversations', sa.Column('ai_pending_since', sa.DateTime(), nullable=True))
    op.create_index('ix_conversations_ai_pending_since', 'conversations', ['ai_pending_since'],
                    postgresql_where=sa.text('ai_pending_since IS NOT NULL'))


def downgrade():
    # the mode and the takeovers are settings, not data the salon would miss; suggestions stay as messages
    op.drop_index('ix_conversations_ai_pending_since', table_name='conversations')
    op.drop_column('conversations', 'ai_pending_since')
    op.drop_column('conversations', 'ai_paused')
    op.drop_constraint('ck_businesses_ai_admin_mode', 'businesses', type_='check')
    op.drop_column('businesses', 'ai_admin_mode')
