"""Salon promo codes (I6a): a code's discount is a loyalty `spent` row with only the discount."""
from alembic import op
import sqlalchemy as sa

revision = '0147_promo_codes'
down_revision = '0146_salon_plans'
branch_labels = None
depends_on = None

_DISCOUNT_OLD = """(discount_currency IS NULL AND discount_amount_exact IS NULL)
        OR (discount_currency IS NOT NULL AND discount_currency COLLATE "C" ~ '^[A-Z]{3}$'
            AND discount_amount_exact IS NOT NULL AND discount_amount_exact > 0
            AND discount_amount_exact <= 9999999999999999.99 AND transaction_type = 'spent'
            AND points_amount <= 0 AND coalesce(cashback_amount_exact, 0) <= 0
        AND (points_amount < 0 OR coalesce(cashback_amount_exact, 0) < 0)
            AND discount_amount_exact >= -coalesce(cashback_amount_exact, 0)
            AND (cashback_currency IS NULL OR cashback_currency = discount_currency))"""
_DISCOUNT_NEW = _DISCOUNT_OLD.replace(
    "AND (points_amount < 0 OR coalesce(cashback_amount_exact, 0) < 0)",
    "AND (points_amount < 0 OR coalesce(cashback_amount_exact, 0) < 0 OR promo_code_id IS NOT NULL)")
_PROMO_ROW = """promo_code_id IS NULL OR (transaction_type = 'spent' AND points_amount = 0
        AND coalesce(cashback_amount, 0) = 0 AND cashback_amount_exact IS NULL AND discount_amount_exact IS NOT NULL)"""


def upgrade():
    op.create_table(
        'promo_codes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('code', sa.String(32), nullable=False),
        sa.Column('percent', sa.Numeric(5, 2), nullable=True),
        sa.Column('amount', sa.Numeric(18, 2), nullable=True),
        sa.Column('currency', sa.String(3), nullable=True),
        sa.Column('starts_on', sa.Date(), nullable=True),
        sa.Column('ends_on', sa.Date(), nullable=True),
        sa.Column('max_uses', sa.Integer(), nullable=True),
        sa.Column('once_per_client', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
        sa.UniqueConstraint('business_id', 'code', name='uq_promo_codes_business_code'),
        sa.CheckConstraint('code = upper(code) AND length(code) BETWEEN 3 AND 32', name='ck_promo_codes_code'),
        sa.CheckConstraint('(percent IS NULL) <> (amount IS NULL)', name='ck_promo_codes_one_kind'),
        sa.CheckConstraint('percent IS NULL OR (percent > 0 AND percent <= 100)', name='ck_promo_codes_percent'),
        sa.CheckConstraint('amount IS NULL OR (amount > 0 AND currency IS NOT NULL)', name='ck_promo_codes_amount'),
        sa.CheckConstraint('max_uses IS NULL OR max_uses > 0', name='ck_promo_codes_max_uses'),
        sa.CheckConstraint('starts_on IS NULL OR ends_on IS NULL OR starts_on <= ends_on', name='ck_promo_codes_dates'),
    )
    op.create_index('ix_promo_codes_business_id', 'promo_codes', ['business_id'])
    op.add_column('loyalty_transactions', sa.Column(
        'promo_code_id', sa.Integer(), sa.ForeignKey('promo_codes.id', ondelete='RESTRICT'), nullable=True))
    op.create_index('ix_loyalty_transactions_promo_code_id', 'loyalty_transactions', ['promo_code_id'])
    op.drop_constraint('ck_loyalty_discount_snapshot', 'loyalty_transactions', type_='check')
    op.create_check_constraint('ck_loyalty_discount_snapshot', 'loyalty_transactions', _DISCOUNT_NEW)
    op.create_check_constraint('ck_loyalty_promo_code_discount', 'loyalty_transactions', _PROMO_ROW)


def downgrade():
    op.execute('LOCK TABLE loyalty_transactions, promo_codes IN ACCESS EXCLUSIVE MODE')
    bind = op.get_bind()
    if bind.execute(sa.text('SELECT 1 FROM loyalty_transactions WHERE promo_code_id IS NOT NULL LIMIT 1')).first():
        raise RuntimeError('Visits carry promo code discounts that only 0147 can hold; settle them first')
    if bind.execute(sa.text('SELECT 1 FROM promo_codes LIMIT 1')).first():
        raise RuntimeError('Promo codes exist and would be lost without 0147; export them first')
    op.drop_constraint('ck_loyalty_promo_code_discount', 'loyalty_transactions', type_='check')
    op.drop_constraint('ck_loyalty_discount_snapshot', 'loyalty_transactions', type_='check')
    op.create_check_constraint('ck_loyalty_discount_snapshot', 'loyalty_transactions', _DISCOUNT_OLD)
    op.drop_index('ix_loyalty_transactions_promo_code_id', table_name='loyalty_transactions')
    op.drop_column('loyalty_transactions', 'promo_code_id')
    op.drop_index('ix_promo_codes_business_id', table_name='promo_codes')
    op.drop_table('promo_codes')
