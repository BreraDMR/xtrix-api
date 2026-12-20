"""Salon payment accounts at the provider (Stripe Connect) for client deposits."""
from alembic import op
import sqlalchemy as sa

revision = '0102_business_payment_accounts'
down_revision = '0101_telegram_login_codes'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'business_payment_accounts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('provider', sa.String(16), nullable=False),
        sa.Column('account_id', sa.String(64), nullable=False, unique=True),
        sa.Column('charges_enabled', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('payouts_enabled', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('details_submitted', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )


def downgrade():
    # the provider account lives on; losing its id here would orphan a salon's payouts
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM business_payment_accounts) THEN
            RAISE EXCEPTION 'Salons have payment accounts; plan the rollback before dropping business_payment_accounts';
        END IF;
    END $$''')
    op.drop_table('business_payment_accounts')
