"""LEGAL-03 (XT-647): the journal of accepted legal texts.

Revision ID: 0172_legal_acceptances
Revises: 0171_marketing_consent_wording
"""
import sqlalchemy as sa

from alembic import op

revision = "0172_legal_acceptances"
down_revision = "0171_marketing_consent_wording"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "legal_acceptances",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("visitor_account_id", sa.Integer(), sa.ForeignKey("visitor_accounts.id", ondelete="CASCADE"),
                  nullable=True),
        sa.Column("document", sa.String(16), nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("accepted_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("(user_id IS NULL) <> (visitor_account_id IS NULL)", name="ck_legal_acceptances_one_subject"),
    )
    op.create_index("ix_legal_acceptances_user_id", "legal_acceptances", ["user_id"])
    op.create_index("ix_legal_acceptances_visitor_account_id", "legal_acceptances", ["visitor_account_id"])


def downgrade():
    op.drop_table("legal_acceptances")
