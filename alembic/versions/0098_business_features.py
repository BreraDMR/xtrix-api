"""Per-salon feature switches. Missing row = the registry default, so existing salons keep everything on."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0098_business_features'
down_revision = '0097_contacts_client_contacts'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('business_features',
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('key', sa.String(50), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('config', postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text("timezone('utc', now())")),
        sa.PrimaryKeyConstraint('business_id', 'key'))


def downgrade():
    # a salon's switches have no older home - refuse rather than turn its features back on silently
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM business_features) THEN
            RAISE EXCEPTION 'Salon feature switches exist; export them and plan the rollback before removing this schema';
        END IF;
    END $$''')
    op.drop_table('business_features')
