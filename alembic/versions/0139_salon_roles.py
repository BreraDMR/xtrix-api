"""Roles and permissions by section (I1): salon roles and the role of a staff member."""
from alembic import op
import sqlalchemy as sa

revision = '0139_salon_roles'
down_revision = '0138_business_owners'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'salon_roles',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('name', sa.String(60), nullable=False),
        sa.Column('sections', sa.JSON(), nullable=False),
        sa.Column('hide_contacts', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('hide_amounts', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('archived_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_salon_roles_business_id', 'salon_roles', ['business_id'])
    # staff keep their four flags; a role is chosen later, so nothing changes for anybody today
    op.add_column('employees', sa.Column('role_ref', sa.String(40), nullable=True))


def downgrade():
    op.execute('LOCK TABLE employees IN ACCESS EXCLUSIVE MODE')
    taken = op.get_bind().execute(sa.text(
        'SELECT id FROM employees WHERE role_ref IS NOT NULL LIMIT 20')).fetchall()
    if taken:
        raise RuntimeError('Staff with a role would fall back to their old flags without 0139; '
                           f'clear their roles first: {[row[0] for row in taken]}')
    op.drop_column('employees', 'role_ref')
    op.drop_table('salon_roles')
