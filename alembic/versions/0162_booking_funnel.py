"""R20: online booking funnel - counters per salon, day, step and link source, nothing about the visitor.

Revision ID: 0162_booking_funnel
Revises: 0161_login_devices
"""
import sqlalchemy as sa

from alembic import op

revision = "0162_booking_funnel"
down_revision = "0161_login_devices"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "booking_funnel_days",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("step", sa.String(16), nullable=False),
        sa.Column("source", sa.String(100), nullable=False, server_default=""),
        sa.Column("count", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("business_id", "day", "step", "source", name="uq_booking_funnel_day"),
    )
    op.create_index("ix_booking_funnel_days_business_id", "booking_funnel_days", ["business_id"])


def downgrade():
    # counters only; the report starts from zero again
    op.drop_index("ix_booking_funnel_days_business_id", table_name="booking_funnel_days")
    op.drop_table("booking_funnel_days")
