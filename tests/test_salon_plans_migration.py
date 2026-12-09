"""0146: salon plans; rolling back refuses to lose them."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect


def test_salon_plans_roll_back_and_forth(db, client, make_user, headers_for):
    config = Config("alembic.ini")
    owner = make_user("business_owner")
    h = headers_for(owner)
    assert client.post("/businesses/", json={"name": "Old", "business_type": "salon"}, headers=h).status_code in (200, 201)
    db.rollback()
    try:
        command.downgrade(config, "0145_visit_source")
        assert "salon_plans" not in inspect(db.get_bind()).get_table_names()
        command.upgrade(config, "head")
        assert client.put("/analytics/plan/2026-05", json={"visits_target": 3}, headers=h).status_code == 200
        db.rollback()
        with pytest.raises(RuntimeError, match="Salon plans"):
            command.downgrade(config, "0145_visit_source")
    finally:
        db.rollback()
        command.upgrade(config, "head")
