"""0175: the SMS journal is about money, so rolling it back must not drop it silently."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError

BEFORE = "0174_visit_client_request"


def _business(db):
    business_id = db.execute(text("INSERT INTO businesses (name, business_type, currency, timezone) "
                                  "VALUES ('Linie', 'salon', 'CZK', 'UTC') RETURNING id")).scalar_one()
    db.commit()
    return business_id


def test_down_and_up_without_a_journal(db):
    _business(db)
    config = Config("alembic.ini")
    try:
        command.downgrade(config, BEFORE)
        assert not inspect(db.get_bind()).has_table("sms_ledger")
        assert not inspect(db.get_bind()).has_table("sms_balances")
    finally:
        command.upgrade(config, "head")
    assert inspect(db.get_bind()).has_table("sms_ledger")


def test_downgrade_refuses_while_the_journal_has_rows(db):
    business_id = _business(db)
    db.execute(text("INSERT INTO sms_ledger (business_id, kind, parts, note, created_at) "
                    "VALUES (:b, 'grant', 5, 'x', now())"), {"b": business_id})
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, BEFORE)
        assert inspect(db.get_bind()).has_table("sms_ledger")
    finally:
        db.rollback()
        command.upgrade(config, "head")


@pytest.mark.parametrize("statement", [
    "INSERT INTO sms_balances (business_id, parts_left, full_level, updated_at) VALUES (:b, -1, 0, now())",
    "INSERT INTO sms_ledger (business_id, kind, parts, created_at) VALUES (:b, 'party', 5, now())",
    "INSERT INTO sms_ledger (business_id, kind, parts, outbox_id, attempt, created_at) VALUES (:b, 'spend', 5, 1, 1, now())",
    "INSERT INTO sms_ledger (business_id, kind, parts, created_at) VALUES (:b, 'refund', 5, now())",
    "INSERT INTO sms_ledger (business_id, kind, parts, created_at) VALUES (:b, 'purchase', 5, now())",
])
def test_the_database_refuses_nonsense(db, statement):
    business_id = _business(db)
    with pytest.raises(IntegrityError):
        db.execute(text(statement), {"b": business_id})
    db.rollback()


@pytest.mark.parametrize("columns,values", [
    ("kind, parts, outbox_id, attempt", "'spend', -1, 7, 1"), ("kind, parts, outbox_id, attempt", "'refund', 1, 7, 1"),
    ("kind, parts, stripe_session_id, amount, currency", "'purchase', 300, 'cs_1', 490, 'CZK'"),
    ("kind, parts", "'gift', 50"),
])
def test_the_database_keeps_each_fact_once(db, columns, values):
    business_id = _business(db)
    statement = text(f"INSERT INTO sms_ledger (business_id, created_at, {columns}) VALUES (:b, now(), {values})")
    db.execute(statement, {"b": business_id})
    db.commit()
    with pytest.raises(IntegrityError):
        db.execute(statement, {"b": business_id})
    db.rollback()
