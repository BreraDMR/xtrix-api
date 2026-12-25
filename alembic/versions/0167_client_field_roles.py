"""D1.4: a salon field can be limited to some roles (`visible_roles`, empty = everyone in the salon).

Revision ID: 0167_client_field_roles
Revises: 0166_google_calendar
"""
import sqlalchemy as sa

from alembic import op

revision = "0167_client_field_roles"
down_revision = "0166_google_calendar"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("client_fields", sa.Column("visible_roles", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("client_fields", "visible_roles")
