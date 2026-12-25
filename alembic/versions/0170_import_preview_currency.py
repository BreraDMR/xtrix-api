"""R27: an import batch remembers the salon currency of its preview.

Revision ID: 0170_import_preview_currency
Revises: 0169_noshow_rule_deposit
"""
import sqlalchemy as sa

from alembic import op

revision = "0170_import_preview_currency"
down_revision = "0169_noshow_rule_deposit"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("import_batches", sa.Column("preview_currency", sa.String(3), nullable=True))


def downgrade():
    op.drop_column("import_batches", "preview_currency")
