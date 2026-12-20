"""Own invoices for subscription payments and their yearly number series."""
from alembic import op
import sqlalchemy as sa

revision = '0103_invoices'
down_revision = '0102_business_payment_accounts'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'invoice_series',
        sa.Column('year', sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column('last_number', sa.Integer(), nullable=False, server_default='0'),
    )
    op.create_table(
        'invoices',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False, index=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='SET NULL'), nullable=True, index=True),
        sa.Column('transaction_id', sa.Integer(), sa.ForeignKey('transactions.id'), nullable=False, unique=True),
        sa.Column('number', sa.String(20), nullable=False, unique=True),
        sa.Column('year', sa.Integer(), nullable=False),
        sa.Column('sequence', sa.Integer(), nullable=False),
        sa.Column('issued_on', sa.Date(), nullable=False),
        sa.Column('supplied_on', sa.Date(), nullable=False),
        sa.Column('due_on', sa.Date(), nullable=False),
        sa.Column('currency', sa.String(3), nullable=False),
        sa.Column('total', sa.Numeric(12, 2), nullable=False),
        sa.Column('base', sa.Numeric(12, 2), nullable=True),
        sa.Column('vat', sa.Numeric(12, 2), nullable=True),
        sa.Column('vat_rate', sa.Numeric(5, 2), nullable=True),
        sa.Column('seller', sa.JSON(), nullable=False),
        sa.Column('buyer', sa.JSON(), nullable=False),
        sa.Column('lines', sa.JSON(), nullable=False),
        sa.Column('pdf', sa.LargeBinary(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('year', 'sequence', name='uq_invoices_year_sequence'),
    )


def downgrade():
    # issued invoices are kept for ten years; dropping them is never a routine rollback
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM invoices) THEN
            RAISE EXCEPTION 'Invoices were issued; plan the rollback before dropping invoices';
        END IF;
    END $$''')
    op.drop_table('invoices')
    op.drop_table('invoice_series')
