"""Referrals (I6b): who brought a client to the salon, the program's referral cashback, one reward per friend."""
from alembic import op
import sqlalchemy as sa

revision = '0148_referrals'
down_revision = '0147_promo_codes'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('loyalty_programs', sa.Column('referral_cashback', sa.Numeric(18, 2), nullable=True))
    op.create_check_constraint('ck_loyalty_programs_referral_cashback', 'loyalty_programs',
                               'referral_cashback IS NULL OR referral_cashback >= 0')
    op.add_column('client_business_relations', sa.Column(
        'referred_by_client_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='SET NULL'), nullable=True))
    op.add_column('client_business_relations', sa.Column('referral_rewarded_at', sa.DateTime(), nullable=True))
    op.create_index('ix_client_business_relations_referred_by_client_id', 'client_business_relations',
                    ['referred_by_client_id'])
    op.create_check_constraint('ck_client_business_relations_not_self_referred', 'client_business_relations',
                               'referred_by_client_id IS NULL OR referred_by_client_id <> client_id')
    op.add_column('loyalty_transactions', sa.Column(
        'referral_client_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='SET NULL'), nullable=True))
    op.create_index('uq_loyalty_transactions_referral', 'loyalty_transactions', ['business_id', 'referral_client_id'],
                    unique=True, postgresql_where=sa.text('referral_client_id IS NOT NULL'))


def downgrade():
    op.execute('LOCK TABLE loyalty_transactions, client_business_relations, loyalty_programs IN ACCESS EXCLUSIVE MODE')
    bind = op.get_bind()
    if bind.execute(sa.text('SELECT 1 FROM loyalty_transactions WHERE referral_client_id IS NOT NULL LIMIT 1')).first():
        raise RuntimeError('Referral rewards were paid and only 0148 tells them apart; export them first')
    if bind.execute(sa.text('SELECT 1 FROM client_business_relations WHERE referred_by_client_id IS NOT NULL LIMIT 1')).first():
        raise RuntimeError('Clients have referrers that would be lost without 0148; export them first')
    op.drop_index('uq_loyalty_transactions_referral', table_name='loyalty_transactions')
    op.drop_column('loyalty_transactions', 'referral_client_id')
    op.drop_constraint('ck_client_business_relations_not_self_referred', 'client_business_relations', type_='check')
    op.drop_index('ix_client_business_relations_referred_by_client_id', table_name='client_business_relations')
    op.drop_column('client_business_relations', 'referral_rewarded_at')
    op.drop_column('client_business_relations', 'referred_by_client_id')
    op.drop_constraint('ck_loyalty_programs_referral_cashback', 'loyalty_programs', type_='check')
    op.drop_column('loyalty_programs', 'referral_cashback')
