"""How long before a visit a guest may still cancel or move it online (R5): a salon setting, 24 hours by default.

businesses.cancel_window_hours: 0 - until the visit starts. Not the late-cancel window, which only marks a cancel.
"""
from alembic import op
import sqlalchemy as sa

revision = '0150_cancel_window'
down_revision = '0149_payroll_sales_share'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('businesses', sa.Column('cancel_window_hours', sa.Integer(), nullable=False, server_default='24'))
    op.create_check_constraint('ck_businesses_cancel_window_hours', 'businesses',
                               'cancel_window_hours BETWEEN 0 AND 336')


def downgrade():
    # a salon's own window would silently become 24 hours again - refuse instead
    op.execute('''DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM businesses WHERE cancel_window_hours <> 24) THEN
            RAISE EXCEPTION 'A salon set its own cancel window; plan the rollback before dropping it';
        END IF;
    END $$''')
    op.drop_constraint('ck_businesses_cancel_window_hours', 'businesses', type_='check')
    op.drop_column('businesses', 'cancel_window_hours')
