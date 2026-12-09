"""Czech is stored as "cs" (J1); "cz" was the old code."""
from alembic import op

revision = '0114_language_cs'
down_revision = '0113_outbox_delivery_status'
branch_labels = None
depends_on = None

# (table, column) holding a language code
_COLUMNS = (
    ('clients', 'language'),
    ('notification_outbox', 'language'),
    ('visitor_push_tokens', 'language'),
    ('message_templates', 'language'),
    ('waitlist_entries', 'language'),
    ('user_preferences', 'language'),
    ('visitor_proof_mail_jobs', 'locale'),
    ('client_telegram_links', 'language'),
    ('telegram_links', 'language'),
    ('telegram_join_requests', 'language'),
)
# the service bot already stored "cs" before; rolling back must leave those as they were
_ALWAYS_CS = {'telegram_links', 'telegram_join_requests'}


def upgrade():
    for table, column in _COLUMNS:
        op.execute(f"UPDATE {table} SET {column} = 'cs' WHERE {column} = 'cz'")


def downgrade():
    for table, column in _COLUMNS:
        if table not in _ALWAYS_CS:
            op.execute(f"UPDATE {table} SET {column} = 'cz' WHERE {column} = 'cs'")
