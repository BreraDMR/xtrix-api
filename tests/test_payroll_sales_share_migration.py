"""0149: the master's part of product sales; rolling back refuses to lose sales credited to masters."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from tests.test_product_sales import shop  # noqa: F401  (fixture)


def _columns(db, table):
    return {c["name"] for c in inspect(db.get_bind()).get_columns(table)}


def test_sales_share_rolls_back_and_forth(db, client, shop):  # noqa: F811
    config = Config("alembic.ini")
    db.rollback()
    try:
        command.downgrade(config, "0148_referrals")
        assert "payroll_sales_share" not in _columns(db, "businesses")
        assert "specialist_id" not in _columns(db, "product_sales")
        command.upgrade(config, "head")
        assert client.get("/businesses/me/payroll-settings", headers=shop["h"]).json()["sales_share"] == 0.0
        sold = client.post("/stock/sales", headers=shop["h"], json={
            "product_id": shop["product"]["id"], "quantity": 1, "payment_method": "cash",
            "specialist_id": shop["owner"].id})
        assert sold.status_code == 201, sold.text
        db.rollback()
        with pytest.raises(Exception, match="credited to masters"):
            command.downgrade(config, "0148_referrals")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0168_client_preferred_channel"
    finally:
        db.rollback()
        command.upgrade(config, "head")
