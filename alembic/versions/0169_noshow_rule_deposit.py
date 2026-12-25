"""R26: the no-show rule can ask an unreliable client for a deposit when they book online.

Revision ID: 0169_noshow_rule_deposit
Revises: 0168_client_preferred_channel
"""
import sqlalchemy as sa

from alembic import op

revision = "0169_noshow_rule_deposit"
down_revision = "0168_client_preferred_channel"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("businesses", sa.Column("noshow_rule_require_deposit", sa.Boolean(), nullable=False,
                                          server_default=sa.false()))
    op.add_column("businesses", sa.Column("noshow_rule_deposit_percent", sa.Integer(), nullable=False,
                                          server_default="50"))
    op.create_check_constraint("ck_businesses_noshow_rule_deposit_percent", "businesses",
                               "noshow_rule_deposit_percent BETWEEN 1 AND 100")
    op.add_column("client_business_relations", sa.Column("deposit_required_at", sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column("client_business_relations", "deposit_required_at")
    op.drop_constraint("ck_businesses_noshow_rule_deposit_percent", "businesses", type_="check")
    op.drop_column("businesses", "noshow_rule_deposit_percent")
    op.drop_column("businesses", "noshow_rule_require_deposit")
