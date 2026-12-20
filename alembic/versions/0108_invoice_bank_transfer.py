"""Invoices paid by bank transfer (I3): how an invoice is paid and when the money came."""
from alembic import op
import sqlalchemy as sa

revision = '0108_invoice_bank_transfer'
down_revision = '0107_business_invoice_details'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('invoices', sa.Column('method', sa.String(16), nullable=False, server_default='card'))
    op.add_column('invoices', sa.Column('paid_at', sa.DateTime(), nullable=True))
    # every invoice so far was issued for a card payment that had already gone through
    op.execute("UPDATE invoices SET paid_at = created_at")


def downgrade():
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM invoices WHERE method <> 'card') THEN
            RAISE EXCEPTION 'Invoices paid by bank transfer exist; plan the rollback before dropping how they were paid';
        END IF;
    END $$''')
    op.drop_column('invoices', 'paid_at')
    op.drop_column('invoices', 'method')
