"""Salon money accounts and their own movements (I3)."""
from alembic import op
import sqlalchemy as sa

revision = '0140_money_accounts'
down_revision = '0139_salon_roles'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'money_accounts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(60), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('currency', sa.String(3), nullable=False),
        sa.Column('opening_balance', sa.Numeric(14, 2), nullable=False, server_default='0'),
        sa.Column('opening_date', sa.Date(), nullable=False),
        sa.Column('payment_methods', sa.JSON(), nullable=False),
        sa.Column('archived_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
        sa.CheckConstraint("kind IN ('cash', 'bank', 'card', 'other')", name='ck_money_accounts_kind'),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name='ck_money_accounts_currency'),
    )
    op.create_index('ix_money_accounts_business_id', 'money_accounts', ['business_id'])
    op.create_table(
        'money_account_entries',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('account_id', sa.Integer(), sa.ForeignKey('money_accounts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('amount', sa.Numeric(14, 2), nullable=False),
        sa.Column('counterpart_account_id', sa.Integer(), sa.ForeignKey('money_accounts.id', ondelete='SET NULL'),
                  nullable=True),
        sa.Column('note', sa.String(300), nullable=True),
        sa.Column('occurred_at', sa.DateTime(), nullable=False),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
        sa.CheckConstraint('amount <> 0', name='ck_money_account_entries_amount'),
        sa.CheckConstraint("kind IN ('transfer', 'manual')", name='ck_money_account_entries_kind'),
    )
    op.create_index('ix_money_account_entries_business_id', 'money_account_entries', ['business_id'])
    op.create_index('ix_money_account_entries_account_id', 'money_account_entries', ['account_id'])
    op.create_index('ix_money_account_entries_occurred_at', 'money_account_entries', ['occurred_at'])


def downgrade():
    op.execute('LOCK TABLE money_account_entries IN ACCESS EXCLUSIVE MODE')
    if op.get_bind().execute(sa.text('SELECT 1 FROM money_account_entries LIMIT 1')).first():
        raise RuntimeError('Money account movements exist and would be lost without 0140; export them first')
    op.drop_table('money_account_entries')
    op.drop_table('money_accounts')
