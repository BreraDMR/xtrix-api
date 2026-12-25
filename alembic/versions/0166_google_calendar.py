"""H3: masters' Google Calendar links (encrypted refresh token, the "Xtrix" calendar) and visit -> event map.

Revision ID: 0166_google_calendar
Revises: 0165_subscription_price_locks
"""
import sqlalchemy as sa

from alembic import op

revision = "0166_google_calendar"
down_revision = "0165_subscription_price_locks"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "google_calendar_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key_id", sa.String(32), nullable=False),
        sa.Column("nonce", sa.LargeBinary(), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("calendar_id", sa.String(255), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("last_error", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", name="uq_google_calendar_links_user"),
    )
    op.create_table(
        "google_calendar_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("link_id", sa.Integer(), sa.ForeignKey("google_calendar_links.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("visit_id", sa.Integer(), sa.ForeignKey("visits.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_id", sa.String(255), nullable=True),
        sa.Column("pending", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("link_id", "visit_id", name="uq_google_calendar_events_link_visit"),
    )
    op.create_index("ix_google_calendar_events_visit_id", "google_calendar_events", ["visit_id"])
    op.create_index("ix_google_calendar_events_pending", "google_calendar_events", ["pending"],
                    postgresql_where=sa.text("pending"))


def downgrade():
    op.drop_index("ix_google_calendar_events_pending", table_name="google_calendar_events")
    op.drop_index("ix_google_calendar_events_visit_id", table_name="google_calendar_events")
    op.drop_table("google_calendar_events")
    op.drop_table("google_calendar_links")
