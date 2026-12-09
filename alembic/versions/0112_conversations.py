"""The salon's inbox (C5): conversations and their messages."""
from alembic import op
import sqlalchemy as sa

revision = '0112_conversations'
down_revision = '0111_salon_telegram'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'conversations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('client_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='SET NULL'), nullable=True),
        sa.Column('channel', sa.String(16), nullable=False),
        sa.Column('external_chat_id', sa.String(64), nullable=False),
        sa.Column('title', sa.String(120), nullable=False),
        sa.Column('last_text', sa.String(200), nullable=False),
        sa.Column('last_message_at', sa.DateTime(), nullable=False),
        sa.Column('unread', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('business_id', 'channel', 'external_chat_id', name='uq_conversations_chat'),
    )
    op.create_index('ix_conversations_business_id', 'conversations', ['business_id'])
    op.create_index('ix_conversations_client_id', 'conversations', ['client_id'])
    op.create_index('ix_conversations_last_message_at', 'conversations', ['last_message_at'])
    op.create_table(
        'conversation_messages',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('conversation_id', sa.Integer(), sa.ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False),
        sa.Column('direction', sa.String(3), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('error', sa.String(100), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_conversation_messages_conversation_id', 'conversation_messages', ['conversation_id'])


def downgrade():
    # clients' messages to the salon exist nowhere else
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM conversation_messages) THEN
            RAISE EXCEPTION 'Salons have inbox messages; plan the rollback before dropping conversations';
        END IF;
    END $$''')
    op.drop_index('ix_conversation_messages_conversation_id', table_name='conversation_messages')
    op.drop_table('conversation_messages')
    op.drop_index('ix_conversations_last_message_at', table_name='conversations')
    op.drop_index('ix_conversations_client_id', table_name='conversations')
    op.drop_index('ix_conversations_business_id', table_name='conversations')
    op.drop_table('conversations')
