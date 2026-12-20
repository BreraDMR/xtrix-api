"""Group classes (H5): seats on a service and the session key on visit items.

Items of different visits used to be forbidden to overlap for one master. Now they may when they
belong to the same group session (same group_key); everything else is as strict as before.
"""
from alembic import op
import sqlalchemy as sa

revision = '0137_group_classes'
down_revision = '0136_resources'
branch_labels = None
depends_on = None

_RANGE = ("(tsrange(date_start-buffer_before_minutes*interval '1 minute',"
          "date_end+buffer_after_minutes*interval '1 minute','[)'))")


def upgrade():
    op.add_column('services', sa.Column('capacity', sa.Integer(), nullable=False, server_default='1'))
    op.create_check_constraint('ck_services_capacity', 'services', 'capacity >= 1')
    op.add_column('visit_items', sa.Column('group_key', sa.String(80), nullable=True))
    op.create_index('ix_visit_items_group_key', 'visit_items', ['group_key'])
    op.execute('ALTER TABLE visit_items DROP CONSTRAINT ex_visit_items_specialist_slot')
    # same master, overlapping, and not the same visit or the same group session -> refused
    op.execute(f'''
        ALTER TABLE visit_items ADD CONSTRAINT ex_visit_items_specialist_slot
        EXCLUDE USING gist (specialist_id WITH =, (coalesce(group_key, 'visit:' || visit_id::text)) WITH <>,
            {_RANGE} WITH &&)
        WHERE (active) DEFERRABLE INITIALLY IMMEDIATE
    ''')


def downgrade():
    op.execute('LOCK TABLE visits, visit_items IN ACCESS EXCLUSIVE MODE')
    shared = op.get_bind().execute(sa.text('''
        SELECT group_key FROM visit_items WHERE active AND group_key IS NOT NULL
        GROUP BY group_key HAVING count(DISTINCT visit_id) > 1 LIMIT 20
    ''')).fetchall()
    if shared:
        raise RuntimeError('Group sessions with several clients can not be kept without 0137; '
                           f'move or cancel them before the downgrade: {[row[0] for row in shared]}')
    op.execute('ALTER TABLE visit_items DROP CONSTRAINT ex_visit_items_specialist_slot')
    op.execute(f'''
        ALTER TABLE visit_items ADD CONSTRAINT ex_visit_items_specialist_slot
        EXCLUDE USING gist (specialist_id WITH =, visit_id WITH <>, {_RANGE} WITH &&)
        WHERE (active) DEFERRABLE INITIALLY IMMEDIATE
    ''')
    op.drop_index('ix_visit_items_group_key', table_name='visit_items')
    op.drop_column('visit_items', 'group_key')
    op.drop_constraint('ck_services_capacity', 'services', type_='check')
    op.drop_column('services', 'capacity')
