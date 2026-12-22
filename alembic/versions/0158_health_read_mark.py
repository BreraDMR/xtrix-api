"""C5: how far the AI has read a conversation for health facts, so a message is read once.

Revision ID: 0158_health_read_mark
Revises: 0157_chat_translation
"""
import sqlalchemy as sa
from alembic import op

revision = "0158_health_read_mark"
down_revision = "0157_chat_translation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversations", sa.Column("health_read_id", sa.Integer(), nullable=True))


def downgrade():
    # only a reading mark: without it the AI would read old messages again, nothing is lost
    op.drop_column("conversations", "health_read_id")
