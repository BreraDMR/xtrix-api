"""0142: money columns FLOAT <-> NUMERIC keep every stored value both ways."""
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text


def _type(db, table, column):
    return str({c["name"]: c["type"] for c in inspect(db.get_bind()).get_columns(table)}[column])


def test_money_numeric_rolls_back_and_forth_keeping_values(db, client, make_user, headers_for):
    config = Config("alembic.ini")
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = client.post("/businesses/", json={"name": "Old", "business_type": "salon", "currency": "CZK"},
                           headers=h).json()
    made = client.post("/expenses/", json={"business_id": business["id"], "amount": 19.99, "currency": "CZK",
                                           "payment_method": "cash", "expense_date": "2026-12-01T10:00:00",
                                           "description": "Soap"}, headers=h)
    assert made.status_code in (200, 201), made.text
    db.rollback()
    read = text("SELECT amount::text FROM expenses WHERE business_id = :b")
    try:
        command.downgrade(config, "0141_statement_import")
        assert _type(db, "expenses", "amount") == "DOUBLE PRECISION"
        assert db.execute(read, {"b": business["id"]}).scalar_one() == "19.99"
        db.rollback()
        command.upgrade(config, "head")
        assert "NUMERIC" in _type(db, "expenses", "amount")
        assert db.execute(read, {"b": business["id"]}).scalar_one() == "19.99"
    finally:
        db.rollback()
        command.upgrade(config, "head")
