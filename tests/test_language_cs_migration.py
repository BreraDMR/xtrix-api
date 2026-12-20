"""0114 moves stored `cz` to `cs` and back on rollback; nothing is lost either way."""
from alembic import command
from alembic.config import Config
from sqlalchemy import text


def test_stored_cz_becomes_cs_and_back(db, client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers)
    client_id = client.post("/clients/", json={"full_name": "Jana", "contact_email": "jana@seznam.cz"},
                            headers=headers).json()["id"]
    db.rollback()
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0113_outbox_delivery_status")
        db.execute(text("UPDATE clients SET language = 'cz' WHERE id = :c"), {"c": client_id})
        db.commit()
        command.upgrade(config, "head")
        assert db.execute(text("SELECT language FROM clients WHERE id = :c"), {"c": client_id}).scalar_one() == "cs"
        db.commit()
        command.downgrade(config, "0113_outbox_delivery_status")
        assert db.execute(text("SELECT language FROM clients WHERE id = :c"), {"c": client_id}).scalar_one() == "cz"
        db.commit()
    finally:
        db.rollback()
        command.upgrade(config, "head")
