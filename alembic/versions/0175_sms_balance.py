"""XT-1229: a salon's prepaid SMS parts and their append-only journal.

Revision ID: 0175_sms_balance
Revises: 0174_visit_client_request
"""
import sqlalchemy as sa

from alembic import op

revision = "0175_sms_balance"
down_revision = "0174_visit_client_request"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sms_balances",
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("parts_left", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("full_level", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("low_warned_at", sa.DateTime(), nullable=True),
        sa.Column("empty_warned_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("parts_left >= 0", name="ck_sms_balances_parts_left"))
    op.create_table(
        "sms_ledger",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Integer(), sa.ForeignKey("businesses.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("parts", sa.Integer(), nullable=False),
        sa.Column("outbox_id", sa.Integer(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=True),
        sa.Column("stripe_session_id", sa.String(255), nullable=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("kind IN ('purchase', 'gift', 'grant', 'spend', 'refund')", name="ck_sms_ledger_kind"),
        sa.CheckConstraint("(kind = 'spend' AND parts < 0) OR (kind <> 'spend' AND parts > 0)",
                           name="ck_sms_ledger_sign"),
        sa.CheckConstraint("kind NOT IN ('spend', 'refund') OR (outbox_id IS NOT NULL AND attempt IS NOT NULL)",
                           name="ck_sms_ledger_message"),
        sa.CheckConstraint("kind <> 'purchase' OR (stripe_session_id IS NOT NULL AND amount IS NOT NULL "
                           "AND currency IS NOT NULL)", name="ck_sms_ledger_purchase"))
    for name, columns, kind in (("spend", ["outbox_id", "attempt"], "spend"),
                                ("refund", ["outbox_id", "attempt"], "refund"),
                                ("purchase", ["stripe_session_id"], "purchase"), ("gift", ["business_id"], "gift")):
        op.create_index(f"uq_sms_ledger_{name}", "sms_ledger", columns, unique=True,
                        postgresql_where=sa.text(f"kind = '{kind}'"))
    op.create_index("ix_sms_ledger_business", "sms_ledger", ["business_id", "id"])
    # money facts: written once, never edited or removed - a mistake is fixed by another entry
    op.execute("""CREATE FUNCTION sms_ledger_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'sms_ledger is append-only';
        END $$;
        CREATE TRIGGER sms_ledger_append_only BEFORE UPDATE OR DELETE ON sms_ledger
            FOR EACH ROW EXECUTE FUNCTION sms_ledger_append_only();""")


def downgrade():
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM sms_ledger) THEN
            RAISE EXCEPTION 'The SMS journal has rows; export them before removing this schema';
        END IF;
    END $$""")
    op.drop_table("sms_ledger")
    op.execute("DROP FUNCTION sms_ledger_append_only()")
    op.drop_table("sms_balances")
