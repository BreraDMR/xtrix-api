"""Translated inbox (R14, J8): the salon's switch, each person's chat language, originals of messages.

Revision ID: 0157_chat_translation
Revises: 0156_leave_requests
"""
import sqlalchemy as sa
from alembic import op

revision = "0157_chat_translation"
down_revision = "0156_leave_requests"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("businesses", sa.Column("chat_translation_enabled", sa.Boolean(), nullable=False,
                                          server_default=sa.false()))
    op.add_column("user_preferences", sa.Column("chat_language", sa.String(5), nullable=True))
    op.add_column("conversations", sa.Column("client_language", sa.String(5), nullable=True))
    op.add_column("conversation_messages", sa.Column("original_text", sa.Text(), nullable=True))
    op.add_column("conversation_messages", sa.Column("original_language", sa.String(5), nullable=True))
    op.add_column("conversation_messages", sa.Column("translation", sa.Text(), nullable=True))
    op.add_column("conversation_messages", sa.Column("translation_language", sa.String(5), nullable=True))


def downgrade():
    # the originals of translated answers are kept for disputes - refuse rather than drop them
    if op.get_bind().execute(sa.text(
            "SELECT EXISTS (SELECT 1 FROM conversation_messages WHERE original_text IS NOT NULL)")).scalar():
        raise RuntimeError("conversation_messages keeps originals of translated answers; "
                           "export them before downgrading below 0157")
    for column in ("translation_language", "translation", "original_language", "original_text"):
        op.drop_column("conversation_messages", column)
    op.drop_column("conversations", "client_language")
    op.drop_column("user_preferences", "chat_language")
    op.drop_column("businesses", "chat_translation_enabled")
