"""Rolling back 0096 must not turn no-shows into planned visits or forget a salon's rule silently."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


def _business(db, **values):
    columns = ", ".join(["name", "business_type", *values])
    params = ", ".join([":name", ":business_type", *(f":{k}" for k in values)])
    business_id = db.execute(text(f"INSERT INTO businesses ({columns}) VALUES ({params}) RETURNING id"),
                             {"name": "Rule salon", "business_type": "salon", **values}).scalar_one()
    db.commit()
    return business_id


@pytest.mark.parametrize("values", [
    {"noshow_rule_enabled": True},
    {"late_cancel_window_hours": 48},
    {"noshow_rule_threshold": 5},
])
def test_downgrade_refuses_while_a_salon_set_its_rule(db, values):
    _business(db, **values)
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0095_notif_message_switches")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0109_business_channel_accounts"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_with_defaults_only_goes_down_and_up(db):
    _business(db)
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0095_notif_message_switches")
    finally:
        command.upgrade(config, "head")
    with db.get_bind().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM businesses")).scalar_one() == 1
