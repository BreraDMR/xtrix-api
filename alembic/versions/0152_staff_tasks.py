"""Tasks for the salon's people (R7).

Revision ID: 0152_staff_tasks
Revises: 0151_service_materials
"""
import sqlalchemy as sa
from alembic import op

revision = "0152_staff_tasks"
down_revision = "0151_service_materials"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "staff_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("assignee_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=True),
        sa.Column("due_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False, server_default="open"),
        sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("status IN ('open', 'done')", name="ck_staff_tasks_status"),
        sa.CheckConstraint("(status = 'done') = (completed_at IS NOT NULL)", name="ck_staff_tasks_completed_at"),
    )
    op.create_index("ix_staff_tasks_id", "staff_tasks", ["id"])
    op.create_index("ix_staff_tasks_business_id", "staff_tasks", ["business_id"])
    op.create_index("ix_staff_tasks_assignee_id", "staff_tasks", ["assignee_id"])
    op.create_index("ix_staff_tasks_client_id", "staff_tasks", ["client_id"])
    op.create_index("ix_staff_tasks_business_assignee_status", "staff_tasks", ["business_id", "assignee_id", "status"])


def downgrade():
    # tasks are the salon's own work - refuse rather than drop them
    if op.get_bind().execute(sa.text("SELECT EXISTS (SELECT 1 FROM staff_tasks)")).scalar():
        raise RuntimeError("staff_tasks has rows; export or remove the tasks before downgrading below 0152")
    op.drop_table("staff_tasks")
