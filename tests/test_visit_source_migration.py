"""0145: visit source and UTM; older visits stay unknown; rolling back keeps the visits and drops only the label."""
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text


def _columns(db):
    return {column["name"] for column in inspect(db.get_bind()).get_columns("visits")}


def test_visit_source_rolls_back_and_forth(db):
    config = Config("alembic.ini")
    db.rollback()
    try:
        command.downgrade(config, "0144_product_sales")
        assert not {"source", "utm_source", "utm_medium", "utm_campaign"} & _columns(db)
        command.upgrade(config, "head")
        assert {"source", "utm_source", "utm_medium", "utm_campaign"} <= _columns(db)
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_rolling_back_keeps_the_visits(db, client, make_user, headers_for):
    from datetime import datetime, timedelta
    config = Config("alembic.ini")
    owner = make_user("business_owner")
    h = headers_for(owner)
    assert client.post("/businesses/", json={"name": "Src", "business_type": "salon"}, headers=h).status_code in (200, 201)
    person = client.post("/clients/", json={"full_name": "Known Source"}, headers=h).json()
    start = (datetime.utcnow() - timedelta(days=1)).replace(microsecond=0)
    made = client.post("/visits/", json={"client_id": person["id"], "specialist_id": owner.id,
                                         "date_start": start.isoformat(),
                                         "date_end": (start + timedelta(hours=1)).isoformat()}, headers=h)
    assert made.status_code in (200, 201), made.text
    db.rollback()
    one = text("SELECT source FROM visits WHERE id = :id")
    assert db.execute(one, {"id": made.json()["id"]}).scalar_one() == "staff"
    db.rollback()
    try:
        command.downgrade(config, "0144_product_sales")
        assert db.execute(text("SELECT count(*) FROM visits WHERE id = :id"), {"id": made.json()["id"]}).scalar_one() == 1
        db.rollback()
        command.upgrade(config, "head")
        # what was lost stays unknown, not guessed
        assert db.execute(one, {"id": made.json()["id"]}).scalar_one() is None
    finally:
        db.rollback()
        command.upgrade(config, "head")
