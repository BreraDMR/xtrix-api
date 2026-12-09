"""Rolling back 0128 drops only the saved segments (filter sets); the clients they describe stay."""
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect


def test_downgrade_drops_the_saved_segments_and_goes_up_again(db, client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    client.post("/businesses/", json={"name": "Segmenty", "business_type": "salon"}, headers=headers)
    client.post("/clients/", json={"full_name": "Segment Client"}, headers=headers)
    assert client.post("/businesses/me/client-segments", json={"name": "All", "filters": {}},
                       headers=headers).status_code == 201
    db.rollback()
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0127_client_tag_colors")
        tables = inspect(db.get_bind()).get_table_names()
        assert "client_segments" not in tables and "clients" in tables
    finally:
        command.upgrade(config, "head")
    assert "client_segments" in inspect(db.get_bind()).get_table_names()
