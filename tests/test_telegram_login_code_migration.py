"""Rolling back 0101 must not quietly take the second factor away from accounts that turned it on."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError


def _linked(db, make_user, login_codes):
    user = make_user("business_owner")
    db.execute(text("INSERT INTO telegram_links (user_id, chat_id, linked_at, login_codes) "
                    "VALUES (:u, 4242, now(), :on)"), {"u": user.id, "on": login_codes})
    db.commit()


def test_downgrade_refuses_while_someone_logs_in_with_codes(db, make_user):
    _linked(db, make_user, True)
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0100_telegram_links")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0129_campaign_audience_filters"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_codes_goes_down_and_up_keeping_the_link(db, make_user):
    _linked(db, make_user, False)
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0100_telegram_links")
        assert not inspect(db.get_bind()).has_table("telegram_login_codes")
    finally:
        command.upgrade(config, "head")
    with db.get_bind().connect() as conn:
        assert conn.execute(text("SELECT chat_id, login_codes FROM telegram_links")).one() == (4242, False)
