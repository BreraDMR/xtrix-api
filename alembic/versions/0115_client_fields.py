"""The salon's own client fields (D1.1) and their values per client."""
from alembic import op
import sqlalchemy as sa

revision = '0115_client_fields'
down_revision = '0114_language_cs'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'client_fields',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('label', sa.String(80), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('options', sa.JSON(), nullable=True),
        sa.Column('required', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('in_card', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('position', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('archived_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_client_fields_business_id', 'client_fields', ['business_id'])
    op.create_table(
        'client_field_values',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('field_id', sa.Integer(), sa.ForeignKey('client_fields.id', ondelete='CASCADE'), nullable=False),
        sa.Column('client_id', sa.Integer(), sa.ForeignKey('clients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('value', sa.JSON(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('field_id', 'client_id', name='uq_client_field_values_field_client'),
    )
    op.create_index('ix_client_field_values_field_id', 'client_field_values', ['field_id'])
    op.create_index('ix_client_field_values_client_id', 'client_field_values', ['client_id'])


def downgrade():
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM client_fields) THEN
            RAISE EXCEPTION 'Salons have their own client fields; plan the rollback before dropping them';
        END IF;
    END $$''')
    op.drop_table('client_field_values')
    op.drop_table('client_fields')
