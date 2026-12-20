"""Co-owners of a salon (I0): every owner has a row; the super owner stays businesses.owner_user_id."""
from alembic import op
import sqlalchemy as sa

revision = '0138_business_owners'
down_revision = '0137_group_classes'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'business_owners',
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('added_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_business_owners_user_id', 'business_owners', ['user_id'])
    # today's salons: their recorded owner is the one and super owner
    op.execute('''
        INSERT INTO business_owners (business_id, user_id)
        SELECT id, owner_user_id FROM businesses WHERE owner_user_id IS NOT NULL
    ''')


def downgrade():
    op.execute('LOCK TABLE business_owners IN ACCESS EXCLUSIVE MODE')
    shared = op.get_bind().execute(sa.text('''
        SELECT o.business_id FROM business_owners o JOIN businesses b ON b.id = o.business_id
        WHERE b.owner_user_id IS DISTINCT FROM o.user_id LIMIT 20
    ''')).fetchall()
    if shared:
        raise RuntimeError('Salons with co-owners can not be kept without 0138; '
                           f'remove the co-owners first: {[row[0] for row in shared]}')
    op.drop_table('business_owners')
