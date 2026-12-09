"""0140: money accounts; rolling back refuses to lose their movements."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text


def test_money_accounts_roll_back_and_forth(db, client, make_user, headers_for):
    config = Config("alembic.ini")
    owner = make_user("business_owner")
    h = headers_for(owner)
    assert client.post("/businesses/", json={"name": "Old", "business_type": "salon"}, headers=h).status_code in (200, 201)
    assert client.post("/businesses/me/accounts", json={"name": "Cash", "kind": "cash", "payment_methods": []},
                       headers=h).status_code == 201
    db.rollback()
    try:
        command.downgrade(config, "0139_salon_roles")
        assert "money_accounts" not in inspect(db.get_bind()).get_table_names()
        command.upgrade(config, "head")
        business_id = db.execute(text("SELECT id FROM businesses ORDER BY id DESC LIMIT 1")).scalar_one()
        account_id = db.execute(text(
            "INSERT INTO money_accounts (business_id, name, kind, currency, opening_balance, opening_date, "
            "payment_methods) VALUES (:b, 'Again', 'cash', 'EUR', 0, CURRENT_DATE, '[]') RETURNING id"),
            {"b": business_id}).scalar_one()
        db.execute(text("INSERT INTO money_account_entries (business_id, account_id, kind, amount, occurred_at) "
                        "VALUES (:b, :a, 'manual', 5, now())"), {"b": business_id, "a": account_id})
        db.commit()
        with pytest.raises(RuntimeError, match="movements"):
            command.downgrade(config, "0139_salon_roles")
    finally:
        db.rollback()
        command.upgrade(config, "head")
