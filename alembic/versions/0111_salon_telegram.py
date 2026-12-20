"""Salons' own Telegram bots (C2): webhook secret, clients' chats, one-time links, handled updates."""
from alembic import op
import sqlalchemy as sa

revision = '0111_salon_telegram'
down_revision = '0110_message_templates'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('business_channel_accounts', sa.Column('webhook_secret_hash', sa.String(64), nullable=True))
    op.create_table(
        'client_telegram_links',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('client_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('chat_id', sa.BigInteger(), nullable=False),
        sa.Column('username', sa.String(64), nullable=True),
        sa.Column('language', sa.String(2), nullable=True),
        sa.Column('linked_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('business_id', 'client_id', name='uq_client_telegram_links_client'),
        sa.UniqueConstraint('business_id', 'chat_id', name='uq_client_telegram_links_chat'),
    )
    op.create_index('ix_client_telegram_links_business_id', 'client_telegram_links', ['business_id'])
    op.create_index('ix_client_telegram_links_client_id', 'client_telegram_links', ['client_id'])
    op.create_table(
        'client_telegram_link_tokens',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('client_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('used_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_client_telegram_link_tokens_business_id', 'client_telegram_link_tokens', ['business_id'])
    op.create_index('ix_client_telegram_link_tokens_client_id', 'client_telegram_link_tokens', ['client_id'])
    op.create_table(
        'salon_telegram_updates',
        sa.Column('channel_account_id', sa.Integer(),
                  sa.ForeignKey('business_channel_accounts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('update_id', sa.BigInteger(), nullable=False, autoincrement=False),
        sa.Column('received_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('channel_account_id', 'update_id'),
    )
    op.create_index('ix_salon_telegram_updates_received_at', 'salon_telegram_updates', ['received_at'])


def downgrade():
    # a linked chat is the client's own consent to hear from the salon there; don't lose it silently
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM client_telegram_links) THEN
            RAISE EXCEPTION 'Clients have linked Telegram chats; plan the rollback before dropping client_telegram_links';
        END IF;
    END $$''')
    op.drop_index('ix_salon_telegram_updates_received_at', table_name='salon_telegram_updates')
    op.drop_table('salon_telegram_updates')
    op.drop_index('ix_client_telegram_link_tokens_client_id', table_name='client_telegram_link_tokens')
    op.drop_index('ix_client_telegram_link_tokens_business_id', table_name='client_telegram_link_tokens')
    op.drop_table('client_telegram_link_tokens')
    op.drop_index('ix_client_telegram_links_client_id', table_name='client_telegram_links')
    op.drop_index('ix_client_telegram_links_business_id', table_name='client_telegram_links')
    op.drop_table('client_telegram_links')
    op.drop_column('business_channel_accounts', 'webhook_secret_hash')
