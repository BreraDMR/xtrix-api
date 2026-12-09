"""Bank statement lines imported onto a money account (I3c): an entry kind and the bank's line id."""
from alembic import op
import sqlalchemy as sa

revision = '0141_statement_import'
down_revision = '0140_money_accounts'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('money_account_entries', sa.Column('external_ref', sa.String(64), nullable=True))
    op.drop_constraint('ck_money_account_entries_kind', 'money_account_entries', type_='check')
    op.create_check_constraint('ck_money_account_entries_kind', 'money_account_entries',
                               "kind IN ('transfer', 'manual', 'import')")
    op.create_index('uq_money_account_entries_external_ref', 'money_account_entries', ['account_id', 'external_ref'],
                    unique=True, postgresql_where=sa.text('external_ref IS NOT NULL'))


def downgrade():
    op.execute('LOCK TABLE money_account_entries IN ACCESS EXCLUSIVE MODE')
    if op.get_bind().execute(sa.text("SELECT 1 FROM money_account_entries WHERE kind = 'import' LIMIT 1")).first():
        raise RuntimeError('Imported bank statement movements exist and would be lost without 0141; export them first')
    op.drop_index('uq_money_account_entries_external_ref', table_name='money_account_entries')
    op.drop_constraint('ck_money_account_entries_kind', 'money_account_entries', type_='check')
    op.create_check_constraint('ck_money_account_entries_kind', 'money_account_entries',
                               "kind IN ('transfer', 'manual')")
    op.drop_column('money_account_entries', 'external_ref')
