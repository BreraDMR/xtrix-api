"""XT-1169: a CRM visit create carries its form's request id, so a retry is the same visit.

Revision ID: 0174_visit_client_request
Revises: 0173_product_purchase_price
"""
import sqlalchemy as sa

from alembic import op

revision = "0174_visit_client_request"
down_revision = "0173_product_purchase_price"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("visits", sa.Column("client_request_id", sa.String(64), nullable=True))
    op.create_index("uq_visits_client_request", "visits", ["business_id", "client_request_id"], unique=True,
                    postgresql_where=sa.text("client_request_id IS NOT NULL"))


def downgrade():
    op.drop_index("uq_visits_client_request", table_name="visits")
    op.drop_column("visits", "client_request_id")
