"""R13: days an approved leave took over, so taking it back gives them back as they were.

Revision ID: 0159_leave_replaced_days
Revises: 0158_health_read_mark
"""
import sqlalchemy as sa
from alembic import op

revision = "0159_leave_replaced_days"
down_revision = "0158_health_read_mark"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("leave_requests", sa.Column("replaced_days", sa.JSON(), nullable=True))


def downgrade():
    # an approval in force would lose the days it took over - refuse rather than drop them
    if op.get_bind().execute(sa.text(
            "SELECT EXISTS (SELECT 1 FROM leave_requests WHERE status = 'approved' AND replaced_days IS NOT NULL)"
    )).scalar():
        raise RuntimeError("approved leave requests keep replaced schedule days; take them back before "
                           "downgrading below 0159")
    op.drop_column("leave_requests", "replaced_days")
