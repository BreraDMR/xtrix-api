"""0148: referrals; rolling back refuses to lose who brought whom or the rewards paid for it."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from app.db.models.loyalty_program import LoyaltyProgram
from tests.tenant_world import build_tenant


def test_referrals_roll_back_and_forth(db, client, make_user, headers_for):
    config = Config("alembic.ini")
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070081")
    friend = client.post("/clients/", json={"full_name": "Alpha Friend", "contact_phone": "+420700819"},
                         headers=a["headers"]).json()
    db.rollback()
    try:
        command.downgrade(config, "0147_promo_codes")
        assert "referral_cashback" not in {c["name"] for c in inspect(db.get_bind()).get_columns("loyalty_programs")}
        command.upgrade(config, "head")
        linked = client.put(f"/loyalty/referrals/{friend['id']}", json={"referred_by_client_id": a["client"]["id"]},
                            headers=a["headers"])
        assert linked.status_code == 200, linked.text
        db.rollback()
        with pytest.raises(RuntimeError, match="referrers"):
            command.downgrade(config, "0147_promo_codes")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0165_subscription_price_locks"
        assert db.query(LoyaltyProgram).count() == 1
    finally:
        db.rollback()
        command.upgrade(config, "head")
