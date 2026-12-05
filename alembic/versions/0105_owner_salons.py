"""Several salons per owner, first step (N3): a salon records its owner, a staff row records its salon.

Both are filled from what is true today: the salon's owner is the business_owner account pointing at it,
a staff member's salon is their owner's salon.
"""
from alembic import op
import sqlalchemy as sa

revision = '0105_owner_salons'
down_revision = '0104_telegram_join_requests'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('businesses', sa.Column('owner_user_id', sa.Integer(),
                                          sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True))
    op.create_index('ix_businesses_owner_user_id', 'businesses', ['owner_user_id'])
    op.add_column('employees', sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id'), nullable=True))
    op.create_index('ix_employees_business_id', 'employees', ['business_id'])
    op.execute('''
        UPDATE businesses b SET owner_user_id = (
            SELECT min(u.id) FROM users u
            WHERE u.business_id = b.id AND u.role = 'business_owner' AND u.deleted_at IS NULL)
    ''')
    op.execute('''
        UPDATE employees e SET business_id = u.business_id
        FROM users u WHERE u.id = e.business_owner_id AND u.business_id IS NOT NULL
    ''')


def downgrade():
    # after this step the two columns can say more than users.business_id does - refuse to drop that
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM businesses b WHERE b.owner_user_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM users u WHERE u.id = b.owner_user_id AND u.business_id = b.id)) THEN
            RAISE EXCEPTION 'An owner has a salon their account does not point at; plan the rollback first';
        END IF;
        IF EXISTS (SELECT 1 FROM employees e JOIN users u ON u.id = e.business_owner_id
                   WHERE e.business_id IS DISTINCT FROM u.business_id AND e.business_id IS NOT NULL) THEN
            RAISE EXCEPTION 'A staff member works in a salon other than the owner''s current one; plan the rollback first';
        END IF;
    END $$''')
    op.drop_index('ix_employees_business_id', table_name='employees')
    op.drop_column('employees', 'business_id')
    op.drop_index('ix_businesses_owner_user_id', table_name='businesses')
    op.drop_column('businesses', 'owner_user_id')
