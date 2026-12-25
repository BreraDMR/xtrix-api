"""LEGAL-02 (XT-646): a marketing consent remembers the version and language of the text the client ticked.

The text has not changed in meaning since it appeared (20.10), so the old opt-ins that name it get that version;
their language is not known and stays empty.

Revision ID: 0171_marketing_consent_wording
Revises: 0170_import_preview_currency
"""
import sqlalchemy as sa

from alembic import op

revision = "0171_marketing_consent_wording"
down_revision = "0170_import_preview_currency"
branch_labels = None
depends_on = None

KEY, VERSION = "booking.marketingConsent", "2026-10-20"


def upgrade():
    op.add_column("marketing_consents", sa.Column("wording", sa.String(64), nullable=True))
    op.add_column("marketing_consents", sa.Column("wording_version", sa.String(16), nullable=True))
    op.add_column("marketing_consents", sa.Column("language", sa.String(5), nullable=True))
    op.add_column("marketing_consent_events", sa.Column("wording_version", sa.String(16), nullable=True))
    op.add_column("marketing_consent_events", sa.Column("language", sa.String(5), nullable=True))
    op.execute(sa.text("UPDATE marketing_consents SET wording = :key, wording_version = :version "
                       "WHERE source IN ('public_booking', 'waitlist')").bindparams(key=KEY, version=VERSION))
    op.execute(sa.text("UPDATE marketing_consent_events SET wording_version = :version WHERE wording = :key")
               .bindparams(key=KEY, version=VERSION))


def downgrade():
    op.drop_column("marketing_consent_events", "language")
    op.drop_column("marketing_consent_events", "wording_version")
    op.drop_column("marketing_consents", "language")
    op.drop_column("marketing_consents", "wording_version")
    op.drop_column("marketing_consents", "wording")
