"""Salons' own channel accounts (C1): encrypted provider keys per salon and channel."""
from alembic import op
import sqlalchemy as sa

revision = '0109_business_channel_accounts'
down_revision = '0108_invoice_bank_transfer'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'business_channel_accounts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('channel', sa.String(16), nullable=False),
        sa.Column('provider', sa.String(32), nullable=False),
        sa.Column('sender', sa.String(255), nullable=False),
        sa.Column('key_id', sa.String(32), nullable=False),
        sa.Column('nonce', sa.LargeBinary(), nullable=False),
        sa.Column('ciphertext', sa.LargeBinary(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('last_error', sa.String(255), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('business_id', 'channel', name='uq_business_channel_accounts_channel'),
    )
    op.create_index('ix_business_channel_accounts_business_id', 'business_channel_accounts', ['business_id'])


def downgrade():
    # the salon typed these keys in once; dropping them silently cuts its messages off
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM business_channel_accounts) THEN
            RAISE EXCEPTION 'Salons have channel accounts; plan the rollback before dropping business_channel_accounts';
        END IF;
    END $$''')
    op.drop_index('ix_business_channel_accounts_business_id', table_name='business_channel_accounts')
    op.drop_table('business_channel_accounts')
