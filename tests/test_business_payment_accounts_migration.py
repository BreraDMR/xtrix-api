"""Rolling back 0102 must not drop the link between a salon and its Stripe account silently."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError


def _business(db):
    business_id = db.execute(text("INSERT INTO businesses (name, business_type, currency, timezone) VALUES ('Linie', 'salon', 'CZK', 'UTC') "
                                  "RETURNING id")).scalar_one()
    db.commit()
    return business_id


def test_downgrade_refuses_while_a_salon_has_an_account(db):
    business_id = _business(db)
    db.execute(text("INSERT INTO business_payment_accounts (business_id, provider, account_id, created_at, updated_at) "
                    "VALUES (:b, 'stripe', 'acct_1', now(), now())"), {"b": business_id})
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0101_telegram_login_codes")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0102_business_payment_accounts"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_accounts_goes_down_and_up(db):
    _business(db)
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0101_telegram_login_codes")
        assert not inspect(db.get_bind()).has_table("business_payment_accounts")
    finally:
        command.upgrade(config, "head")
    assert inspect(db.get_bind()).has_table("business_payment_accounts")
