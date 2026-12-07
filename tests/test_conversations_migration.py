"""Rolling back 0112 must not drop clients' messages to the salon silently."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError


def _business(client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    return client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers).json()["id"]


def test_downgrade_refuses_while_the_inbox_has_messages(db, client, make_user, headers_for):
    business_id = _business(client, make_user, headers_for)
    conversation_id = db.execute(text(
        "INSERT INTO conversations (business_id, channel, external_chat_id, title, last_text, last_message_at, unread, "
        "created_at) VALUES (:b, 'telegram', '555', '', '', now(), 0, now()) RETURNING id"), {"b": business_id}).scalar_one()
    db.execute(text("INSERT INTO conversation_messages (conversation_id, direction, text, status, created_at) "
                    "VALUES (:c, 'in', 'Hi', 'received', now())"), {"c": conversation_id})
    db.commit()
    config = Config("alembic.ini")
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0111_salon_telegram")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0129_campaign_audience_filters"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_downgrade_without_messages_goes_down_and_up(db, client, make_user, headers_for):
    _business(client, make_user, headers_for)
    # make_user's session still reads users; dropping a table with a key to users would wait on it
    db.rollback()
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0111_salon_telegram")
        assert not inspect(db.get_bind()).has_table("conversations")
    finally:
        command.upgrade(config, "head")
    assert inspect(db.get_bind()).has_table("conversation_messages")
