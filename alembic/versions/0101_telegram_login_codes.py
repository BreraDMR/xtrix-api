"""Login codes through the service bot: a switch on the linked chat and the issued codes."""
from alembic import op
import sqlalchemy as sa

revision = '0101_telegram_login_codes'
down_revision = '0100_telegram_links'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('telegram_links', sa.Column('login_codes', sa.Boolean(), nullable=False,
                                              server_default=sa.false()))
    op.create_table(
        'telegram_login_codes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('purpose', sa.String(16), nullable=False),
        sa.Column('code_hash', sa.String(64), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('used_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_telegram_login_codes_user_id', 'telegram_login_codes', ['user_id'])


def downgrade():
    # dropping the switch would quietly take a second factor away from these accounts
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM telegram_links WHERE login_codes) THEN
            RAISE EXCEPTION 'Some accounts log in with Telegram codes; turn them off before dropping the switch';
        END IF;
    END $$''')
    op.drop_index('ix_telegram_login_codes_user_id', table_name='telegram_login_codes')
    op.drop_table('telegram_login_codes')
    op.drop_column('telegram_links', 'login_codes')
