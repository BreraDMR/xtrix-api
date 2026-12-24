"""R22: the salon's read-only API keys, its outgoing webhooks and their delivery queue.

Revision ID: 0164_salon_api
Revises: 0163_payment_iban
"""
import sqlalchemy as sa

from alembic import op

revision = "0164_salon_api"
down_revision = "0163_payment_iban"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "salon_api_keys",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("prefix", sa.String(16), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("key_hash", name="uq_salon_api_keys_hash"),
    )
    op.create_index("ix_salon_api_keys_business_id", "salon_api_keys", ["business_id"])
    op.create_table(
        "salon_webhooks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("url", sa.String(500), nullable=False),
        sa.Column("secret", sa.String(64), nullable=False),
        sa.Column("events", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_status", sa.String(16), nullable=True),
        sa.Column("last_error", sa.String(200), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_salon_webhooks_business_id", "salon_webhooks", ["business_id"])
    op.create_table(
        "salon_webhook_deliveries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("webhook_id", sa.Integer(), sa.ForeignKey("salon_webhooks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event", sa.String(32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("response_code", sa.Integer(), nullable=True),
    )
    op.create_index("ix_salon_webhook_deliveries_webhook_id", "salon_webhook_deliveries", ["webhook_id"])
    op.create_index("ix_salon_webhook_deliveries_due", "salon_webhook_deliveries", ["status", "next_attempt_at"])


def downgrade():
    # keys and hooks are set up again by the owner; pending deliveries are dropped
    op.drop_index("ix_salon_webhook_deliveries_due", table_name="salon_webhook_deliveries")
    op.drop_index("ix_salon_webhook_deliveries_webhook_id", table_name="salon_webhook_deliveries")
    op.drop_table("salon_webhook_deliveries")
    op.drop_index("ix_salon_webhooks_business_id", table_name="salon_webhooks")
    op.drop_table("salon_webhooks")
    op.drop_index("ix_salon_api_keys_business_id", table_name="salon_api_keys")
    op.drop_table("salon_api_keys")
