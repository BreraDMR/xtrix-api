"""0147: promo codes; rolling back refuses to lose codes or the discounts booked with them."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from tests.tenant_world import build_tenant


def test_promo_codes_roll_back_and_forth(db, client, make_user, headers_for):
    config = Config("alembic.ini")
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070061")
    db.rollback()
    try:
        command.downgrade(config, "0146_salon_plans")
        assert "promo_codes" not in inspect(db.get_bind()).get_table_names()
        command.upgrade(config, "head")
        code = client.post("/loyalty/promo-codes", json={"code": "BACK10", "percent": 10}, headers=a["headers"])
        assert code.status_code == 201, code.text
        db.rollback()
        with pytest.raises(RuntimeError, match="Promo codes exist"):
            command.downgrade(config, "0146_salon_plans")
        applied = client.post("/loyalty/promo-codes/apply", headers=a["headers"], json={
            "code": "BACK10", "visit_id": a["visit"]["id"], "client_id": a["client"]["id"]})
        assert applied.status_code == 200, applied.text
        db.rollback()
        with pytest.raises(RuntimeError, match="promo code discounts"):
            command.downgrade(config, "0146_salon_plans")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0165_subscription_price_locks"
    finally:
        db.rollback()
        command.upgrade(config, "head")
