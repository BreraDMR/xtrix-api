"""Rolling back 0110 must not drop salons' own message texts silently."""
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


def test_downgrade_refuses_while_salons_have_templates(db):
    business_id = _business(db)
    db.execute(text("INSERT INTO message_templates (business_id, kind, language, subject, body, created_at, updated_at) "
                    "VALUES (:b, 'booking_reminder', 'en', 'Hi', 'Hi {name}', now(), now())"), {"b": business_id})
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0109_business_channel_accounts")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0129_campaign_audience_filters"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_templates_goes_down_and_up(db):
    _business(db)
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0109_business_channel_accounts")
        assert not inspect(db.get_bind()).has_table("message_templates")
    finally:
        command.upgrade(config, "head")
    assert inspect(db.get_bind()).has_table("message_templates")
