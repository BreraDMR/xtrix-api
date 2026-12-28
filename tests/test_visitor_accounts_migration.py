"""A migration roundtrip must leave every preexisting CRM/legacy-portal row unchanged."""
import json

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, inspect, select, text

from app.api.core.clock import utcnow
from app.db.models.google_identity import GoogleIdentity
from app.db.models.visitor_account import VisitorAccount, VisitorGoogleIdentity, GOOGLE_ISSUER
from tests.money_columns import as_float_money

NEW_TABLES = {"visitor_accounts", "visitor_google_identities"}


def legacy_rows(bind):
    metadata = MetaData()
    metadata.reflect(bind=bind)
    with bind.connect() as connection:
        return {table.name: sorted(json.dumps(dict(row), sort_keys=True, default=str)
                for row in connection.execute(select(*[as_float_money(column) for column in table.c
                    if not ((table.name == "visits" and column.name in {"series_id", "currency_snapshot", "manual_payment_recorded_at", "source", "utm_source", "utm_medium", "utm_campaign"}) or (table.name == "loyalty_transactions" and column.name in {"cashback_currency", "cashback_amount_exact", "cashback_balance_after_exact", "discount_currency", "discount_amount_exact"}) or (table.name == "employees" and column.name in {"base_salary_currency", "base_salary_exact", "business_id", "role_ref"}) or (table.name == "salary_calculations" and column.name in {"currency", "salary_period_id", "business_id_snapshot", "total_revenue_exact", "commission_amount_exact", "base_salary_exact", "total_salary_exact", "adjustments_total_exact", "total_with_adjustments_exact", "paid_amount_exact", "warnings", "rule_applied", "status", "accrued_at", "accrued_by_id", "accrued_total", "accrued_lines"}) or (table.name in {"salary_adjustments", "salary_payments"} and column.name in {"currency", "amount_exact"}) or (table.name == "expenses" and column.name == "salary_payment_id"))])).mappings())
                for table in metadata.sorted_tables if table.name not in NEW_TABLES | {"visitor_challenges", "visitor_sessions", "visitor_grants", "visitor_claims", "alembic_version", "client_cashback_balances", "salary_periods", "financial_archives", "financial_archive_jobs", "released_slot_jobs", "visit_price_corrections", "visitor_proof_mail_jobs", "visit_settlement_entries", "visitor_push_tokens", "client_contacts", "business_features", "telegram_links", "telegram_link_tokens", "telegram_updates", "telegram_login_codes", "business_payment_accounts", "invoice_series", "invoices", "telegram_join_requests", "business_channel_accounts", "message_templates", "client_telegram_links", "client_telegram_link_tokens", "salon_telegram_updates", "conversations", "conversation_messages", "client_fields", "client_field_values", "client_tag_colors", "client_segments", "client_merges", "marketing_consent_events", "visit_reviews", "visit_series", "calendar_feeds", "resources", "service_resources", "business_owners", "salon_roles", "money_accounts", "money_account_entries", "stock_locations", "stock_levels", "stock_movements", "product_sales", "salon_plans", "promo_codes", "payroll_rules", "payroll_schemes", "employee_payroll_schemes", "salary_calculation_lines", "salary_adjustment_templates", "service_materials", "staff_tasks", "visit_work_records", "visit_photos", "leave_requests", "booking_funnel_days", "salon_api_keys", "salon_webhooks", "salon_webhook_deliveries", "subscription_price_locks", "google_calendar_links", "google_calendar_events", "legal_acceptances", "sms_balances", "sms_ledger"}}


def test_visitor_creation_does_not_create_or_modify_a_crm_identity(db, make_user):
    user = make_user(email="same-address@example.com")
    user_id = user.id
    db.add(GoogleIdentity(user_id=user_id, subject="same-provider-subject"))
    db.commit()
    db.rollback()
    before = legacy_rows(db.get_bind())
    visitor = VisitorAccount(email_canonical=" SAME-ADDRESS@example.com ", email_verified_at=utcnow())
    db.add(visitor)
    db.flush()
    db.add(VisitorGoogleIdentity(account_id=visitor.id, issuer=GOOGLE_ISSUER, subject="same-provider-subject"))
    db.commit()
    db.rollback()
    assert legacy_rows(db.get_bind()) == before
    # Matching CRM email/Google subject still grants no CRM, business or client link.
    assert {fk.column.table.name for table in (VisitorAccount.__table__, VisitorGoogleIdentity.__table__)
            for fk in table.foreign_keys} == {"visitor_accounts"}


def test_0078_0079_roundtrip_has_one_head_and_preserves_all_legacy_rows(db, make_user):
    make_user()
    db.rollback()
    bind = db.get_bind()
    before = legacy_rows(bind)
    config = Config("alembic.ini")
    assert ScriptDirectory.from_config(config).get_heads() == ["0175_sms_balance"]
    try:
        command.downgrade(config, "0078_waitlist_open_range")
        assert not (NEW_TABLES & set(inspect(bind).get_table_names()))
        assert legacy_rows(bind) == before
        command.upgrade(config, "0079_visitor_accounts")
        assert NEW_TABLES <= set(inspect(bind).get_table_names())
        assert legacy_rows(bind) == before
        with bind.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM visitor_accounts")).scalar() == 0
        command.downgrade(config, "0078_waitlist_open_range")
        assert legacy_rows(bind) == before
    finally:
        db.rollback()
        command.upgrade(config, "head")
    assert legacy_rows(bind) == before
