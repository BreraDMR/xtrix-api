"""R18: up to three reminders, each N hours before the visit; null keeps the one the day before.

Revision ID: 0160_reminder_offsets
Revises: 0159_leave_replaced_days
"""
import sqlalchemy as sa
from alembic import op

revision = "0160_reminder_offsets"
down_revision = "0159_leave_replaced_days"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("notification_settings", sa.Column("reminder_hours_before", sa.JSON(), nullable=True))


def downgrade():
    # a setting only: salons fall back to the reminder the day before
    op.drop_column("notification_settings", "reminder_hours_before")
