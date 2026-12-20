"""The salon's own details for invoices it receives (I2): legal name, address, IČO, DIČ."""
from alembic import op
import sqlalchemy as sa

revision = '0107_business_invoice_details'
down_revision = '0106_business_share_clients'
branch_labels = None
depends_on = None

COLUMNS = (('billing_name', sa.String(255)), ('billing_address', sa.Text()), ('ico', sa.String(20)),
           ('dic', sa.String(20)))


def upgrade():
    for name, kind in COLUMNS:
        op.add_column('businesses', sa.Column(name, kind, nullable=True))


def downgrade():
    # issued invoices keep their own snapshot; refuse only if a salon filled details that would be lost
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM businesses WHERE billing_name IS NOT NULL OR billing_address IS NOT NULL
                   OR ico IS NOT NULL OR dic IS NOT NULL) THEN
            RAISE EXCEPTION 'Salons have invoice details; export them or plan the rollback first';
        END IF;
    END $$''')
    for name, _ in reversed(COLUMNS):
        op.drop_column('businesses', name)
