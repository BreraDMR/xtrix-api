"""Rolling back 0111 must not drop clients' linked Telegram chats silently."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError


def _salon_and_client(client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    business_id = client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers).json()["id"]
    client_id = client.post("/clients/", json={"full_name": "Jana", "contact_email": "jana@seznam.cz"},
                            headers=headers).json()["id"]
    return business_id, client_id


def test_downgrade_refuses_while_clients_have_linked_chats(db, client, make_user, headers_for):
    business_id, client_id = _salon_and_client(client, make_user, headers_for)
    db.execute(text("INSERT INTO client_telegram_links (business_id, client_id, chat_id, linked_at) "
                    "VALUES (:b, :c, 555, now())"), {"b": business_id, "c": client_id})
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0110_message_templates")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0129_campaign_audience_filters"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_links_goes_down_and_up(db, client, make_user, headers_for):
    _salon_and_client(client, make_user, headers_for)
    # make_user's session still reads users; dropping a table with a key to users would wait on it
    db.rollback()
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0110_message_templates")
        assert not inspect(db.get_bind()).has_table("client_telegram_links")
        assert "webhook_secret_hash" not in {c["name"] for c in inspect(db.get_bind()).get_columns("business_channel_accounts")}
    finally:
        command.upgrade(config, "head")
    assert inspect(db.get_bind()).has_table("client_telegram_links")
