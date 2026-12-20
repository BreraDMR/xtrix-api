"""Rolling back 0104 must not quietly drop who confirmed whom for which salon."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError


def test_downgrade_refuses_while_requests_exist(db):
    db.execute(text("INSERT INTO telegram_join_requests (chat_id, status, created_at) VALUES (4242, 'pending', now())"))
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0103_invoices")
        assert inspect(db.get_bind()).has_table("telegram_join_requests")
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_requests_goes_down_and_up(db):
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0103_invoices")
        assert not inspect(db.get_bind()).has_table("telegram_join_requests")
    finally:
        command.upgrade(config, "head")
    assert inspect(db.get_bind()).has_table("telegram_join_requests")
