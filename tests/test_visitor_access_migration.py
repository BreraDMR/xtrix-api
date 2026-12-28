"""The access migration leaves every preexisting CRM and visitor row unchanged."""
from datetime import timedelta
import json

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import MetaData, inspect, select, text
from sqlalchemy.exc import ProgrammingError

from app.db.models.client_portal import ClientPortalSession, ClientPortalToken
from app.db.models.visitor_account import VisitorGoogleIdentity
from app.db.models.visitor_auth import VisitorChallenge, VisitorSession
from tests.test_visitor_access_models import NOW, seed_access_world
from tests.money_columns import as_float_money

NEW_TABLES = {"visitor_grants", "visitor_claims"}


@pytest.fixture
def access_world(db):
    return seed_access_world(db)


def previous_rows(bind):
    metadata = MetaData()
    metadata.reflect(bind=bind)
    with bind.connect() as connection:
        return {table.name: sorted(json.dumps(dict(row), sort_keys=True, default=str)
                for row in connection.execute(select(*[as_float_money(column) for column in table.c
                    if not ((table.name == "visit_items" and column.name in {"parallel", "group_key"}) or (table.name == "services" and column.name == "capacity") or (table.name == "visits" and column.name in {"series_id", "currency_snapshot", "manual_payment_recorded_at", "source", "client_request_id", "utm_source", "utm_medium", "utm_campaign", "tip_amount"}) or (table.name == "loyalty_transactions" and column.name in {"cashback_currency", "cashback_amount_exact", "cashback_balance_after_exact", "discount_currency", "discount_amount_exact"}) or (table.name == "employees" and column.name in {"base_salary_currency", "base_salary_exact", "business_id", "role_ref"}) or (table.name == "salary_calculations" and column.name in {"currency", "salary_period_id", "business_id_snapshot", "total_revenue_exact", "commission_amount_exact", "base_salary_exact", "total_salary_exact", "adjustments_total_exact", "total_with_adjustments_exact", "paid_amount_exact", "warnings", "rule_applied", "status", "accrued_at", "accrued_by_id", "accrued_total", "accrued_lines"}) or (table.name in {"salary_adjustments", "salary_payments"} and column.name in {"currency", "amount_exact"}) or (table.name == "expenses" and column.name == "salary_payment_id") or (table.name == "businesses" and column.name in {"specialist_type", "late_cancel_window_hours", "noshow_rule_enabled", "noshow_rule_threshold", "noshow_rule_period_months", "noshow_rule_tag", "noshow_rule_block_online", "is_demo", "owner_user_id", "share_clients", "billing_name", "billing_address", "ico", "dic", "ai_admin_mode", "payroll_materials_mode", "tips_enabled", "payroll_tips_share", "payroll_sales_share", "cancel_window_hours", "morning_digest_enabled", "morning_digest_hour", "morning_digest_channel", "deletion_requested_at", "deletion_scheduled_for", "deletion_requested_by", "chat_translation_enabled", "payment_iban", "noshow_rule_require_deposit", "noshow_rule_deposit_percent"}) or (table.name == "products" and column.name == "currency") or (table.name == "visits" and column.name == "late_cancel") or (table.name == "client_business_relations" and column.name in {"online_booking_blocked_at", "referred_by_client_id", "referral_rewarded_at", "deposit_required_at"}) or (table.name == "loyalty_programs" and column.name == "referral_cashback") or (table.name == "clients" and column.name == "preferred_channel") or (table.name == "loyalty_transactions" and column.name in {"promo_code_id", "referral_client_id"}))])).mappings())
                for table in metadata.sorted_tables if table.name not in NEW_TABLES | {"alembic_version", "client_cashback_balances", "salary_periods", "financial_archives", "financial_archive_jobs", "released_slot_jobs", "visit_price_corrections", "visitor_proof_mail_jobs", "visit_settlement_entries", "visitor_push_tokens", "client_contacts", "business_features", "telegram_links", "telegram_link_tokens", "telegram_updates", "telegram_login_codes", "business_payment_accounts", "invoice_series", "invoices", "telegram_join_requests", "business_channel_accounts", "message_templates", "client_telegram_links", "client_telegram_link_tokens", "salon_telegram_updates", "conversations", "conversation_messages", "client_fields", "client_field_values", "client_tag_colors", "client_segments", "client_merges", "marketing_consent_events", "visit_reviews", "visit_series", "calendar_feeds", "resources", "service_resources", "business_owners", "salon_roles", "money_accounts", "money_account_entries", "stock_locations", "stock_levels", "stock_movements", "product_sales", "salon_plans", "promo_codes", "payroll_rules", "payroll_schemes", "employee_payroll_schemes", "salary_calculation_lines", "salary_adjustment_templates", "service_materials", "staff_tasks", "visit_work_records", "visit_photos", "leave_requests", "booking_funnel_days", "salon_api_keys", "salon_webhooks", "salon_webhook_deliveries", "subscription_price_locks", "google_calendar_links", "google_calendar_events", "legal_acceptances", "sms_balances", "sms_ledger"}}


def seed_prior_credentials(db, world):
    db.add(VisitorGoogleIdentity(subject="unchanged-google-principal", account_id=world["one"]))
    db.add(VisitorSession(account_id=world["one"], token_hash="1" * 64,
        created_at=NOW, expires_at=NOW + timedelta(days=30)))
    db.add(VisitorChallenge(purpose="reset", account_id=world["one"], email_canonical="owner.one@example.com",
        token_hash="2" * 64, created_at=NOW, expires_at=NOW + timedelta(minutes=30)))
    db.add(ClientPortalToken(business_id=world["business"], client_id=world["client"],
        token_hash="3" * 64, created_at=NOW, expires_at=NOW + timedelta(minutes=30)))
    db.add(ClientPortalSession(business_id=world["business"], client_id=world["client"],
        token_hash="4" * 64, created_at=NOW, expires_at=NOW + timedelta(days=30)))
    db.commit()
    db.rollback()


def test_0080_0081_roundtrip_preserves_all_previous_rows_and_never_backfills_email_links(db, access_world):
    seed_prior_credentials(db, access_world)
    bind, config = db.get_bind(), Config("alembic.ini")
    before = previous_rows(bind)
    assert ScriptDirectory.from_config(config).get_heads() == ["0175_sms_balance"]
    try:
        for _ in range(2):
            command.downgrade(config, "0080_visitor_auth_credentials")
            assert not NEW_TABLES & set(inspect(bind).get_table_names())
            assert previous_rows(bind) == before
            command.upgrade(config, "0081_visitor_access")
            assert NEW_TABLES <= set(inspect(bind).get_table_names())
            assert previous_rows(bind) == before
            with bind.connect() as connection:
                assert connection.execute(text("SELECT count(*) FROM visitor_grants")).scalar_one() == 0
                assert connection.execute(text("SELECT count(*) FROM visitor_claims")).scalar_one() == 0
    finally:
        db.rollback()
        command.upgrade(config, "head")
    assert previous_rows(bind) == before


def test_partial_ddl_failure_restores_old_revision_and_does_not_leave_grants_or_modify_previous_rows(db, access_world):
    seed_prior_credentials(db, access_world)
    bind, config = db.get_bind(), Config("alembic.ini")
    before = previous_rows(bind)
    try:
        command.downgrade(config, "0080_visitor_auth_credentials")
        with bind.begin() as connection:
            connection.execute(text("CREATE TABLE visitor_claims (sentinel integer NOT NULL)"))
            connection.execute(text("INSERT INTO visitor_claims VALUES (42)"))
        with pytest.raises(ProgrammingError):
            command.upgrade(config, "0081_visitor_access")
        assert not inspect(bind).has_table("visitor_grants")
        with bind.connect() as connection:
            assert connection.execute(text("SELECT sentinel FROM visitor_claims")).scalars().all() == [42]
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0080_visitor_auth_credentials"
        assert previous_rows(bind) == before
    finally:
        db.rollback()
        with bind.begin() as connection:
            connection.execute(text("DROP TABLE IF EXISTS visitor_claims"))
        command.upgrade(config, "head")
    assert previous_rows(bind) == before
