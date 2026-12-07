"""Rolling back 0095 must not silently forget what a salon switched on or off."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


def _salon_settings(db, **switches):
    business_id = db.execute(text("INSERT INTO businesses (name, business_type) VALUES ('Switch salon', 'salon') RETURNING id")).scalar_one()
    columns = ", ".join(switches)
    values = ", ".join(f":{name}" for name in switches)
    db.execute(text(f"INSERT INTO notification_settings (business_id, created_at, updated_at, {columns}) "
                    f"VALUES (:business_id, now(), now(), {values})"), {"business_id": business_id, **switches})
    db.commit()


@pytest.mark.parametrize("switches", [
    {"birthday_greetings_enabled": True},
    {"visit_followups_enabled": True},
    {"crm_visit_messages_enabled": False},
])
def test_downgrade_refuses_to_drop_a_changed_switch(db, switches):
    _salon_settings(db, **switches)
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0094_visitor_push_tokens")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0129_campaign_audience_filters"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_with_only_default_switches_goes_down_and_up(db):
    _salon_settings(db, birthday_greetings_enabled=False)
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0094_visitor_push_tokens")
    finally:
        command.upgrade(config, "head")
    with db.get_bind().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM notification_settings")).scalar_one() == 1
