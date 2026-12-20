"""0143: stock locations and the stock journal; rolling back refuses to lose the journal."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect


def test_stock_locations_roll_back_and_forth(db, client, make_user, headers_for):
    config = Config("alembic.ini")
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = client.post("/businesses/", json={"name": "Old", "business_type": "salon"}, headers=h).json()
    product = client.post("/products/", json={"business_id": business["id"], "name": "Wax", "quantity": 3},
                          headers=h).json()
    assert client.post("/stock/locations", json={"name": "Back room"}, headers=h).status_code == 201
    db.rollback()
    try:
        command.downgrade(config, "0142_money_numeric")
        assert "stock_locations" not in inspect(db.get_bind()).get_table_names()
        command.upgrade(config, "head")
        assert client.post("/stock/receipts", json={"product_id": product["id"], "quantity": 2},
                           headers=h).status_code == 201
        db.rollback()
        with pytest.raises(RuntimeError, match="Stock journal"):
            command.downgrade(config, "0142_money_numeric")
    finally:
        db.rollback()
        command.upgrade(config, "head")
