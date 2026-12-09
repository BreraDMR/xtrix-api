"""Rolling back 0127 drops only the salon's tag colours; the tags on the client cards stay."""
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text


def test_downgrade_keeps_the_tags_on_the_cards_and_goes_up_again(db, client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    client.post("/businesses/", json={"name": "Barvy", "business_type": "salon"}, headers=headers)
    client_id = client.post("/clients/", json={"full_name": "Barvy Client"}, headers=headers).json()["id"]
    client.put(f"/clients/{client_id}/profile", json={"tags": ["vip"]}, headers=headers)
    assert client.put("/businesses/me/client-tags", json={"name": "vip", "color": "red"},
                      headers=headers).status_code == 200
    db.rollback()
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0116_client_field_flags")
        assert "client_tag_colors" not in inspect(db.get_bind()).get_table_names()
        with db.get_bind().connect() as conn:
            tags = conn.execute(text("SELECT tags FROM client_business_relations WHERE client_id = :c"),
                                {"c": client_id}).scalar_one()
        assert tags == ["vip"]
    finally:
        command.upgrade(config, "head")
    assert "client_tag_colors" in inspect(db.get_bind()).get_table_names()
