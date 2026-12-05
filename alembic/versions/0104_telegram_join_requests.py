"""Join requests in the service bot: "I work at salon X" from a chat without an account (N1)."""
from alembic import op
import sqlalchemy as sa

revision = '0104_telegram_join_requests'
down_revision = '0103_invoices'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'telegram_join_requests',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('chat_id', sa.BigInteger(), nullable=False),
        sa.Column('username', sa.String(64), nullable=True),
        sa.Column('language', sa.String(2), nullable=True),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('full_name', sa.String(120), nullable=True),
        sa.Column('salon_name', sa.String(120), nullable=True),
        sa.Column('email', sa.String(254), nullable=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='SET NULL'), nullable=True),
        sa.Column('decided_by_user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('decided_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_telegram_join_requests_chat_id', 'telegram_join_requests', ['chat_id'])
    op.create_index('uq_telegram_join_requests_open_chat', 'telegram_join_requests', ['chat_id'], unique=True,
                    postgresql_where=sa.text("status IN ('name', 'salon', 'email', 'pending')"))


def downgrade():
    # requests say who confirmed whom for which salon - refuse rather than drop that quietly
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM telegram_join_requests) THEN
            RAISE EXCEPTION 'Telegram join requests exist; export them or plan the rollback before dropping the table';
        END IF;
    END $$''')
    op.drop_index('uq_telegram_join_requests_open_chat', table_name='telegram_join_requests')
    op.drop_index('ix_telegram_join_requests_chat_id', table_name='telegram_join_requests')
    op.drop_table('telegram_join_requests')
