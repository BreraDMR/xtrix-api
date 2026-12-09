"""Rolling back 0113 must not drop delivery reports silently."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError


def _columns(db):
    return {c["name"] for c in inspect(db.get_bind()).get_columns("notification_outbox")}


def test_downgrade_refuses_while_reports_exist(db):
    db.execute(text("INSERT INTO notification_outbox (event_key, kind, channel, recipient, payload, status, attempts, "
                    "scheduled_at, created_at, updated_at, delivery_status) VALUES ('k', 'booking_reminder', 'sms', "
                    "'+420777999888', '{}', 'sent', 1, now(), now(), now(), 'delivered')"))
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0112_conversations")
        assert "delivery_status" in _columns(db)
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_reports_goes_down_and_up(db):
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0112_conversations")
        assert "delivery_status" not in _columns(db)
    finally:
        command.upgrade(config, "head")
    assert "delivered_at" in _columns(db)
