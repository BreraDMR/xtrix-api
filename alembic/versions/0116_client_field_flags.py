"""Client fields (D1.4): shown in the visit window and asked in online booking."""
from alembic import op
import sqlalchemy as sa

revision = '0116_client_field_flags'
down_revision = '0115_client_fields'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('client_fields', sa.Column('in_visit', sa.Boolean(), nullable=False, server_default='false'))
    op.add_column('client_fields', sa.Column('in_booking', sa.Boolean(), nullable=False, server_default='false'))


def downgrade():
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM client_fields WHERE in_visit OR in_booking) THEN
            RAISE EXCEPTION 'Client fields are shown in visits or online booking; plan the rollback before dropping that';
        END IF;
    END $$''')
    op.drop_column('client_fields', 'in_booking')
    op.drop_column('client_fields', 'in_visit')
