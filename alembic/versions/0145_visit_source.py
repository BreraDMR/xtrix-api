"""Where a visit came from (I5a): online booking with the UTM of its link, the CRM, an import."""
from alembic import op
import sqlalchemy as sa

revision = '0145_visit_source'
down_revision = '0144_product_sales'
branch_labels = None
depends_on = None


def upgrade():
    # old visits stay null: their source is unknown, never guessed
    op.add_column('visits', sa.Column('source', sa.String(10), nullable=True))
    op.add_column('visits', sa.Column('utm_source', sa.String(100), nullable=True))
    op.add_column('visits', sa.Column('utm_medium', sa.String(100), nullable=True))
    op.add_column('visits', sa.Column('utm_campaign', sa.String(100), nullable=True))
    op.create_check_constraint('ck_visits_source', 'visits', "source IN ('online', 'staff', 'import')")


def downgrade():
    # like 0133's series link: the visits stay, only the label of where they came from goes
    op.drop_constraint('ck_visits_source', 'visits', type_='check')
    for column in ('utm_campaign', 'utm_medium', 'utm_source', 'source'):
        op.drop_column('visits', column)
