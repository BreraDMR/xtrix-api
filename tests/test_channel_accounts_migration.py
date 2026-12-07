"""Rolling back 0109 must not drop salons' channel keys silently."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError


def _business(db):
    business_id = db.execute(text("INSERT INTO businesses (name, business_type, currency, timezone) "
                                  "VALUES ('Linie', 'salon', 'CZK', 'UTC') RETURNING id")).scalar_one()
    db.commit()
    return business_id


def test_downgrade_refuses_while_a_salon_has_channel_keys(db):
    business_id = _business(db)
    db.execute(text("INSERT INTO business_channel_accounts (business_id, channel, provider, sender, key_id, nonce, "
                    "ciphertext, status, created_at, updated_at) VALUES (:b, 'email', 'smtp', 'a@b.cz', 'k', "
                    "'\\x00', '\\x00', 'unverified', now(), now())"), {"b": business_id})
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0108_invoice_bank_transfer")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() \
                == "0129_campaign_audience_filters"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_accounts_goes_down_and_up(db):
    _business(db)
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0108_invoice_bank_transfer")
        assert not inspect(db.get_bind()).has_table("business_channel_accounts")
    finally:
        command.upgrade(config, "head")
    assert inspect(db.get_bind()).has_table("business_channel_accounts")
