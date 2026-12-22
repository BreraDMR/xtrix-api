"""R19: which device each session signed in from, so a new device can be told apart and a session ended.

Revision ID: 0161_login_devices
Revises: 0160_reminder_offsets
"""
import sqlalchemy as sa
from alembic import op

revision = "0161_login_devices"
down_revision = "0160_reminder_offsets"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("refresh_tokens", sa.Column("device", sa.String(120), nullable=True))
    # keyed hash of the app's device id (or the browser's user agent), never the raw value
    op.add_column("refresh_tokens", sa.Column("device_hash", sa.String(64), nullable=True))
    # a refresh hands out a new row; this keeps when the session itself began
    op.add_column("refresh_tokens", sa.Column("signed_in_at", sa.DateTime(), nullable=True))
    op.create_index("ix_refresh_tokens_user_device", "refresh_tokens", ["user_id", "device_hash"])


def downgrade():
    # labels only: older sessions just show no device and every next sign-in counts as known
    op.drop_index("ix_refresh_tokens_user_device", table_name="refresh_tokens")
    op.drop_column("refresh_tokens", "signed_in_at")
    op.drop_column("refresh_tokens", "device_hash")
    op.drop_column("refresh_tokens", "device")
