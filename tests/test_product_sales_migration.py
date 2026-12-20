"""0144: product sales; rolling back refuses to lose them."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect


def test_product_sales_roll_back_and_forth(db, client, make_user, headers_for):
    config = Config("alembic.ini")
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = client.post("/businesses/", json={"name": "Old", "business_type": "salon"}, headers=h).json()
    product = client.post("/products/", json={"business_id": business["id"], "name": "Wax", "quantity": 3,
                                              "price_per_unit": 10}, headers=h).json()
    db.rollback()
    try:
        command.downgrade(config, "0143_stock_locations")
        assert "product_sales" not in inspect(db.get_bind()).get_table_names()
        command.upgrade(config, "head")
        assert client.post("/stock/sales", json={"product_id": product["id"], "quantity": 1,
                                                 "payment_method": "cash"}, headers=h).status_code == 201
        db.rollback()
        with pytest.raises(RuntimeError, match="Product sales"):
            command.downgrade(config, "0143_stock_locations")
    finally:
        db.rollback()
        command.upgrade(config, "head")
