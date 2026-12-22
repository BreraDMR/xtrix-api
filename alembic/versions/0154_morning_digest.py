"""The owners' morning digest (R11): off by default, at an hour of the salon's day, by e-mail or Telegram.

Revision ID: 0154_morning_digest
Revises: 0153_visit_work
"""
import sqlalchemy as sa
from alembic import op

revision = "0154_morning_digest"
down_revision = "0153_visit_work"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("businesses", sa.Column("morning_digest_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("businesses", sa.Column("morning_digest_hour", sa.Integer(), nullable=False, server_default="8"))
    op.add_column("businesses", sa.Column("morning_digest_channel", sa.String(10), nullable=False, server_default="email"))
    op.create_check_constraint("ck_businesses_morning_digest_hour", "businesses", "morning_digest_hour BETWEEN 0 AND 23")
    op.create_check_constraint("ck_businesses_morning_digest_channel", "businesses",
                               "morning_digest_channel IN ('email', 'telegram')")


def downgrade():
    # a salon that turned the digest on would silently stop getting it - refuse instead
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM businesses WHERE morning_digest_enabled) THEN
            RAISE EXCEPTION 'A salon turned the morning digest on; plan the rollback before dropping it';
        END IF;
    END $$''')
    op.drop_constraint("ck_businesses_morning_digest_channel", "businesses", type_="check")
    op.drop_constraint("ck_businesses_morning_digest_hour", "businesses", type_="check")
    op.drop_column("businesses", "morning_digest_channel")
    op.drop_column("businesses", "morning_digest_hour")
    op.drop_column("businesses", "morning_digest_enabled")
