"""R23: the price a payer pays for a plan is locked; a rise waits for the first renewal 60 days after the letter.

Payers with a live paid subscription keep today's plan price as their locked price.

Revision ID: 0165_subscription_price_locks
Revises: 0164_salon_api
"""
import sqlalchemy as sa

from alembic import op

revision = "0165_subscription_price_locks"
down_revision = "0164_salon_api"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "subscription_price_locks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("subscription_plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("price", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("next_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("next_price_from", sa.DateTime(), nullable=True),
        sa.Column("noticed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "plan_id", name="uq_subscription_price_lock"),
    )
    op.create_index("ix_subscription_price_locks_plan_id", "subscription_price_locks", ["plan_id"])
    op.execute("""
        INSERT INTO subscription_price_locks (user_id, plan_id, price, currency)
        SELECT DISTINCT s.user_id, s.plan_id, round(p.price::numeric, 2), upper(left(coalesce(p.currency, 'eur'), 3))
        FROM subscriptions s JOIN subscription_plans p ON p.id = s.plan_id
        WHERE NOT s.is_trial AND NOT p.is_trial AND p.price > 0
          AND s.status IN ('active', 'pending_cancellation', 'past_due')
    """)


def downgrade():
    # renewals go back to the plan's current price
    op.drop_index("ix_subscription_price_locks_plan_id", table_name="subscription_price_locks")
    op.drop_table("subscription_price_locks")
