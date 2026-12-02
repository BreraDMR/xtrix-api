"""Rolling back 0097 must not drop extra phones and emails, their labels or opt-outs silently."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


def _client_with_contacts(db, *contacts):
    client_id = db.execute(text(
        "INSERT INTO clients (full_name, contact_phone) VALUES ('Jana', '+420777000111') RETURNING id")).scalar_one()
    for contact in contacts:
        values = {"kind": "phone", "label": None, "is_primary": False, "notify": True, **contact}
        db.execute(text(
            "INSERT INTO client_contacts (client_id, kind, value, label, is_primary, notify) "
            "VALUES (:c, :kind, :value, :label, :is_primary, :notify)"), {"c": client_id, **values})
    db.commit()


@pytest.mark.parametrize("contacts", [
    [{"value": "+420777000111", "is_primary": True}, {"value": "+420777000222"}],
    [{"value": "+420777000111", "is_primary": True, "label": "work"}],
    [{"value": "+420777000111", "is_primary": True, "notify": False}],
])
def test_downgrade_refuses_while_a_contact_has_no_older_home(db, contacts):
    _client_with_contacts(db, *contacts)
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0096_noshow_attendance")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0102_business_payment_accounts"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_with_primary_contacts_only_goes_down_and_up(db):
    _client_with_contacts(db, {"value": "+420777000111", "is_primary": True})
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0096_noshow_attendance")
    finally:
        command.upgrade(config, "head")
    with db.get_bind().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM clients")).scalar_one() == 1
