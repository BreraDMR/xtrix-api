"""Formula and before/after photos of a visit (R9).

Revision ID: 0153_visit_work
Revises: 0152_staff_tasks
"""
import sqlalchemy as sa
from alembic import op

revision = "0153_visit_work"
down_revision = "0152_staff_tasks"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "visit_work_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("visit_id", sa.Integer(), sa.ForeignKey("visits.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("formula", sa.Text(), nullable=True),
        sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("visit_id", name="uq_visit_work_records_visit"),
    )
    op.create_index("ix_visit_work_records_id", "visit_work_records", ["id"])
    op.create_index("ix_visit_work_records_business_id", "visit_work_records", ["business_id"])
    op.create_index("ix_visit_work_records_client_id", "visit_work_records", ["client_id"])
    op.create_table(
        "visit_photos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("visit_id", sa.Integer(), sa.ForeignKey("visits.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("storage_key", sa.String(255), nullable=False, unique=True),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("uploaded_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("kind IN ('before', 'after')", name="ck_visit_photos_kind"),
    )
    op.create_index("ix_visit_photos_id", "visit_photos", ["id"])
    op.create_index("ix_visit_photos_business_id", "visit_photos", ["business_id"])
    op.create_index("ix_visit_photos_visit_id", "visit_photos", ["visit_id"])
    op.create_index("ix_visit_photos_client_id", "visit_photos", ["client_id"])


def downgrade():
    # formulas and photos are the salon's records of its work - refuse rather than drop them
    bind = op.get_bind()
    for table in ("visit_work_records", "visit_photos"):
        if bind.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")).scalar():
            raise RuntimeError(f"{table} has rows; export or remove them before downgrading below 0153")
    op.drop_table("visit_photos")
    op.drop_table("visit_work_records")
