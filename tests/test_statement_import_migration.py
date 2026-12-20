"""0141: imported bank statement lines; rolling back refuses to lose them, plain entries roll back fine."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text


def _entry_columns(db):
    return {column["name"] for column in inspect(db.get_bind()).get_columns("money_account_entries")}


def test_statement_import_rolls_back_and_forth(db, client, make_user, headers_for):
    config = Config("alembic.ini")
    owner = make_user("business_owner")
    h = headers_for(owner)
    assert client.post("/businesses/", json={"name": "Old", "business_type": "salon"}, headers=h).status_code in (200, 201)
    account = client.post("/businesses/me/accounts", json={"name": "Bank", "kind": "bank", "payment_methods": []},
                          headers=h)
    assert account.status_code == 201
    db.rollback()
    try:
        command.downgrade(config, "0140_money_accounts")
        assert "external_ref" not in _entry_columns(db)
        command.upgrade(config, "head")
        assert "external_ref" in _entry_columns(db)
        db.execute(text("INSERT INTO money_account_entries (business_id, account_id, kind, amount, external_ref, "
                        "occurred_at) SELECT business_id, id, 'import', 5, 'tx-1', now() FROM money_accounts "
                        "WHERE id = :a"), {"a": account.json()["id"]})
        db.commit()
        with pytest.raises(RuntimeError, match="Imported"):
            command.downgrade(config, "0140_money_accounts")
    finally:
        db.rollback()
        command.upgrade(config, "head")
