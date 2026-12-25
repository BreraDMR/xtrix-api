"""An owner's own request to delete the salon (R12): asked when, deleted when, by whom.

Revision ID: 0155_salon_deletion
Revises: 0154_morning_digest
"""
import sqlalchemy as sa
from alembic import op

revision = "0155_salon_deletion"
down_revision = "0154_morning_digest"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("businesses", sa.Column("deletion_requested_at", sa.DateTime(), nullable=True))
    op.add_column("businesses", sa.Column("deletion_scheduled_for", sa.DateTime(), nullable=True))
    # no FK: the request outlives the account that made it
    op.add_column("businesses", sa.Column("deletion_requested_by", sa.Integer(), nullable=True))
    op.create_check_constraint("ck_businesses_deletion_dates", "businesses",
                               "(deletion_requested_at IS NULL) = (deletion_scheduled_for IS NULL)")
    op.create_index("ix_businesses_deletion_scheduled_for", "businesses", ["deletion_scheduled_for"],
                    postgresql_where=sa.text("deletion_scheduled_for IS NOT NULL"))


def downgrade():
    # dropping a pending request would reopen the booking link and keep a salon the owner asked to delete
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM businesses WHERE deletion_scheduled_for IS NOT NULL AND deleted_at IS NULL) THEN
            RAISE EXCEPTION 'A salon is waiting for deletion; plan the rollback before dropping the request';
        END IF;
    END $$''')
    op.drop_index("ix_businesses_deletion_scheduled_for", table_name="businesses")
    op.drop_constraint("ck_businesses_deletion_dates", "businesses", type_="check")
    op.drop_column("businesses", "deletion_requested_by")
    op.drop_column("businesses", "deletion_scheduled_for")
    op.drop_column("businesses", "deletion_requested_at")
