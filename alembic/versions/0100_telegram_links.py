"""Staff Telegram chats for the Xtrix service bot: links, one-time link tokens, handled updates."""
from alembic import op
import sqlalchemy as sa

revision = '0100_telegram_links'
down_revision = '0099_business_is_demo'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'telegram_links',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('chat_id', sa.BigInteger(), nullable=False, unique=True),
        sa.Column('username', sa.String(64), nullable=True),
        sa.Column('language', sa.String(2), nullable=True),
        sa.Column('linked_at', sa.DateTime(), nullable=False),
    )
    op.create_table(
        'telegram_link_tokens',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('used_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_telegram_link_tokens_user_id', 'telegram_link_tokens', ['user_id'])
    op.create_table(
        'telegram_updates',
        sa.Column('update_id', sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column('received_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_telegram_updates_received_at', 'telegram_updates', ['received_at'])


def downgrade():
    # linked chats have no older home - refuse rather than silently cut staff off their alerts
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM telegram_links) THEN
            RAISE EXCEPTION 'Telegram chats are linked; unlink them or plan the rollback before dropping telegram_links';
        END IF;
    END $$''')
    op.drop_index('ix_telegram_updates_received_at', table_name='telegram_updates')
    op.drop_table('telegram_updates')
    op.drop_index('ix_telegram_link_tokens_user_id', table_name='telegram_link_tokens')
    op.drop_table('telegram_link_tokens')
    op.drop_table('telegram_links')
