"""R21: the salon's own IBAN for QR bank payments (SPD); empty = no QR.

Revision ID: 0163_payment_iban
Revises: 0162_booking_funnel
"""
import sqlalchemy as sa

from alembic import op

revision = "0163_payment_iban"
down_revision = "0162_booking_funnel"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("businesses", sa.Column("payment_iban", sa.String(34), nullable=True))


def downgrade():
    # the salon types its account in again; nothing else keeps it
    op.drop_column("businesses", "payment_iban")
