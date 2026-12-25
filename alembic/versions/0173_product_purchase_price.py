"""XT-1200: the purchase price of a product, for the materials cost.

Revision ID: 0173_product_purchase_price
Revises: 0172_legal_acceptances
"""
import sqlalchemy as sa

from alembic import op

revision = "0173_product_purchase_price"
down_revision = "0172_legal_acceptances"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("products", sa.Column("purchase_price", sa.Numeric(14, 2), nullable=True))


def downgrade():
    op.drop_column("products", "purchase_price")
