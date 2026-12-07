"""Rolling back 0116 must not drop the "in the visit" and "in online booking" choices silently."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError


def _business(client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    return client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers).json()["id"]


def test_downgrade_refuses_while_a_field_is_in_booking(db, client, make_user, headers_for):
    business_id = _business(client, make_user, headers_for)
    db.execute(text("INSERT INTO client_fields (business_id, label, kind, required, in_card, in_booking, in_visit, "
                    "position, created_at) VALUES (:b, 'Skin', 'text', false, true, true, false, 0, now())"),
               {"b": business_id})
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0115_client_fields")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0129_campaign_audience_filters"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_flags_goes_down_and_up(db, client, make_user, headers_for):
    _business(client, make_user, headers_for)
    db.rollback()
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0115_client_fields")
        assert "in_booking" not in {c["name"] for c in inspect(db.get_bind()).get_columns("client_fields")}
    finally:
        command.upgrade(config, "head")
    assert "in_visit" in {c["name"] for c in inspect(db.get_bind()).get_columns("client_fields")}
