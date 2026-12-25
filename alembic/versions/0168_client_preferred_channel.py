"""C4: the channel a client prefers for visit messages (whatsapp | sms), first in the salon's chain.

Revision ID: 0168_client_preferred_channel
Revises: 0167_client_field_roles
"""
import sqlalchemy as sa

from alembic import op

revision = "0168_client_preferred_channel"
down_revision = "0167_client_field_roles"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("clients", sa.Column("preferred_channel", sa.String(16), nullable=True))


def downgrade():
    op.drop_column("clients", "preferred_channel")
