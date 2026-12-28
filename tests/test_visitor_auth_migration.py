"""Credential migrations cannot modify existing visitor identity or CRM data."""
import json

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import MetaData, inspect, select, text
from sqlalchemy.exc import ProgrammingError

from app.api.core.clock import utcnow
from app.db.models.visitor_account import GOOGLE_ISSUER, VisitorAccount, VisitorGoogleIdentity
from app.db.models.visitor_auth import VisitorChallenge, VisitorSession
from tests.money_columns import as_float_money

NEW_TABLES = {"visitor_challenges", "visitor_sessions"}


def before_auth_rows(bind):
    metadata = MetaData()
    metadata.reflect(bind=bind)
    with bind.connect() as connection:
        return {table.name: sorted(json.dumps(dict(row), sort_keys=True, default=str)
                for row in connection.execute(select(*[as_float_money(column) for column in table.c
                    if not ((table.name == "visits" and column.name in {"series_id", "currency_snapshot", "manual_payment_recorded_at", "source", "utm_source", "utm_medium", "utm_campaign"}) or (table.name == "loyalty_transactions" and column.name in {"cashback_currency", "cashback_amount_exact", "cashback_balance_after_exact", "discount_currency", "discount_amount_exact"}) or (table.name == "employees" and column.name in {"base_salary_currency", "base_salary_exact", "business_id", "role_ref"}) or (table.name == "salary_calculations" and column.name in {"currency", "salary_period_id", "business_id_snapshot", "total_revenue_exact", "commission_amount_exact", "base_salary_exact", "total_salary_exact", "adjustments_total_exact", "total_with_adjustments_exact", "paid_amount_exact", "warnings", "rule_applied", "status", "accrued_at", "accrued_by_id", "accrued_total", "accrued_lines"}) or (table.name in {"salary_adjustments", "salary_payments"} and column.name in {"currency", "amount_exact"}) or (table.name == "expenses" and column.name == "salary_payment_id"))])).mappings())
                for table in metadata.sorted_tables if table.name not in NEW_TABLES | {"visitor_grants", "visitor_claims", "alembic_version", "client_cashback_balances", "salary_periods", "financial_archives", "financial_archive_jobs", "released_slot_jobs", "visit_price_corrections", "visitor_proof_mail_jobs", "visit_settlement_entries", "visitor_push_tokens", "client_contacts", "business_features", "telegram_links", "telegram_link_tokens", "telegram_updates", "telegram_login_codes", "business_payment_accounts", "invoice_series", "invoices", "telegram_join_requests", "business_channel_accounts", "message_templates", "client_telegram_links", "client_telegram_link_tokens", "salon_telegram_updates", "conversations", "conversation_messages", "client_fields", "client_field_values", "client_tag_colors", "client_segments", "client_merges", "marketing_consent_events", "visit_reviews", "visit_series", "calendar_feeds", "resources", "service_resources", "business_owners", "salon_roles", "money_accounts", "money_account_entries", "stock_locations", "stock_levels", "stock_movements", "product_sales", "salon_plans", "promo_codes", "payroll_rules", "payroll_schemes", "employee_payroll_schemes", "salary_calculation_lines", "salary_adjustment_templates", "service_materials", "staff_tasks", "visit_work_records", "visit_photos", "leave_requests", "booking_funnel_days", "salon_api_keys", "salon_webhooks", "salon_webhook_deliveries", "subscription_price_locks", "google_calendar_links", "google_calendar_events", "legal_acceptances", "sms_balances", "sms_ledger"}}


def seed_identity(db, make_user):
    make_user(email="shared-address@example.com")
    visitor = VisitorAccount(email_canonical="shared-address@example.com", email_verified_at=utcnow())
    db.add(visitor)
    db.flush()
    db.add(VisitorGoogleIdentity(account_id=visitor.id, issuer=GOOGLE_ISSUER, subject="unchanged-subject"))
    db.commit()
    visitor_id = visitor.id
    db.rollback()
    return visitor_id


def test_creating_auth_records_does_not_create_or_change_a_crm_or_account(db, make_user):
    owner_id = seed_identity(db, make_user)
    bind = db.get_bind()
    before = before_auth_rows(bind)
    from datetime import timedelta
    now = utcnow()
    db.add(VisitorChallenge(purpose="reset", account_id=owner_id, email_canonical="shared-address@example.com",
        token_hash="a" * 64, created_at=now, expires_at=now + timedelta(minutes=30)))
    db.add(VisitorSession(account_id=owner_id, token_hash="b" * 64, created_at=now,
        expires_at=now + timedelta(days=30)))
    db.commit()
    db.rollback()
    assert before_auth_rows(bind) == before


def test_0079_0080_roundtrip_has_one_head_and_keeps_all_previous_rows(db, make_user):
    seed_identity(db, make_user)
    bind = db.get_bind()
    before = before_auth_rows(bind)
    config = Config("alembic.ini")
    assert ScriptDirectory.from_config(config).get_heads() == ["0175_sms_balance"]
    try:
        command.downgrade(config, "0079_visitor_accounts")
        assert not (NEW_TABLES & set(inspect(bind).get_table_names()))
        assert before_auth_rows(bind) == before
        command.upgrade(config, "0080_visitor_auth_credentials")
        assert NEW_TABLES <= set(inspect(bind).get_table_names())
        assert before_auth_rows(bind) == before
        command.downgrade(config, "0079_visitor_accounts")
        assert before_auth_rows(bind) == before
    finally:
        db.rollback()
        command.upgrade(config, "head")
    assert before_auth_rows(bind) == before


def test_failed_upgrade_rolls_back_created_tables_and_keeps_the_old_revision(db, make_user):
    seed_identity(db, make_user)
    bind = db.get_bind()
    before = before_auth_rows(bind)
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0079_visitor_accounts")
        # A deliberate local-only collision occurs after challenge DDL has run.
        with bind.begin() as connection:
            connection.execute(text("CREATE TABLE visitor_sessions (sentinel integer NOT NULL)"))
            connection.execute(text("INSERT INTO visitor_sessions VALUES (42)"))
        with pytest.raises(ProgrammingError):
            command.upgrade(config, "0080_visitor_auth_credentials")
        assert not inspect(bind).has_table("visitor_challenges")
        with bind.connect() as connection:
            assert connection.execute(text("SELECT sentinel FROM visitor_sessions")).scalars().all() == [42]
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0079_visitor_accounts"
        assert before_auth_rows(bind) == before
    finally:
        db.rollback()
        with bind.begin() as connection:
            connection.execute(text("DROP TABLE IF EXISTS visitor_sessions"))
        command.upgrade(config, "head")
    assert before_auth_rows(bind) == before
