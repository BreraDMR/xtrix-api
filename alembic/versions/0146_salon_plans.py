"""The salon's monthly plan (I5b): revenue in the salon currency and the number of visits."""
from alembic import op
import sqlalchemy as sa

revision = '0146_salon_plans'
down_revision = '0145_visit_source'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'salon_plans',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_id', sa.Integer(), sa.ForeignKey('businesses.id', ondelete='CASCADE'), nullable=False),
        sa.Column('month', sa.Date(), nullable=False),
        sa.Column('currency', sa.String(3), nullable=False),
        sa.Column('revenue_target', sa.Numeric(14, 2), nullable=True),
        sa.Column('visits_target', sa.Integer(), nullable=True),
        sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
        sa.UniqueConstraint('business_id', 'month', name='uq_salon_plans_business_month'),
        sa.CheckConstraint('extract(day from month) = 1', name='ck_salon_plans_month'),
        sa.CheckConstraint('revenue_target IS NULL OR revenue_target >= 0', name='ck_salon_plans_revenue'),
        sa.CheckConstraint('visits_target IS NULL OR visits_target >= 0', name='ck_salon_plans_visits'),
    )


def downgrade():
    op.execute('LOCK TABLE salon_plans IN ACCESS EXCLUSIVE MODE')
    if op.get_bind().execute(sa.text('SELECT 1 FROM salon_plans LIMIT 1')).first():
        raise RuntimeError('Salon plans exist and would be lost without 0146; export them first')
    op.drop_table('salon_plans')
