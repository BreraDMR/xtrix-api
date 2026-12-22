"""Masters' requests for a vacation, sick leave or a day off (R13).

Revision ID: 0156_leave_requests
Revises: 0155_salon_deletion
"""
import sqlalchemy as sa
from alembic import op

revision = "0156_leave_requests"
down_revision = "0155_salon_deletion"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "leave_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("specialist_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("date_from", sa.Date(), nullable=False),
        sa.Column("date_to", sa.Date(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("decided_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("kind IN ('vacation', 'sick', 'day_off')", name="ck_leave_requests_kind"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected', 'cancelled')",
                           name="ck_leave_requests_status"),
        sa.CheckConstraint("date_to >= date_from", name="ck_leave_requests_period"),
        sa.CheckConstraint("(status IN ('approved', 'rejected')) = (decided_at IS NOT NULL)",
                           name="ck_leave_requests_decided"),
    )
    op.create_index("ix_leave_requests_id", "leave_requests", ["id"])
    op.create_index("ix_leave_requests_business_id", "leave_requests", ["business_id"])
    op.create_index("ix_leave_requests_specialist_id", "leave_requests", ["specialist_id"])
    op.create_index("ix_leave_requests_business_status", "leave_requests", ["business_id", "status"])


def downgrade():
    # requests and decisions are the salon's records - refuse rather than drop them
    if op.get_bind().execute(sa.text("SELECT EXISTS (SELECT 1 FROM leave_requests)")).scalar():
        raise RuntimeError("leave_requests has rows; export or remove them before downgrading below 0156")
    op.drop_table("leave_requests")
