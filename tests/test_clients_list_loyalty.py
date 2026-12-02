"""The clients list carries each client's loyalty balance, read for the whole page at once."""
from decimal import Decimal

from sqlalchemy import event

from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.client_cashback_balance import ClientCashbackBalance
from app.db.models.loyalty_program import LoyaltyLevel, LoyaltyProgram


def _salon(client, make_user, headers_for, name):
    owner = make_user("business_owner", full_name=f"{name} Owner", email=f"{name.lower()}.owner@example.com")
    headers = headers_for(owner)
    r = client.post("/businesses/", json={"name": f"{name} Salon", "business_type": "salon"}, headers=headers)
    assert r.status_code in (200, 201), r.text
    return headers, r.json()["id"]


def _client(client, headers, n):
    r = client.post("/clients/", json={"full_name": f"Klientka {n}", "contact_phone": f"+42077710{n:04d}"}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _relation(db, client_id, business_id, **values):
    # creating a client through the API already links it to the salon
    relation = db.query(ClientBusinessRelation).filter_by(client_id=client_id, business_id=business_id).one()
    for key, value in values.items():
        setattr(relation, key, value)


def _loyalty(items):
    return {item["id"]: item["loyalty"] for item in items}


def test_list_carries_points_level_and_each_cashback_wallet(client, db, make_user, headers_for):
    headers, business = _salon(client, make_user, headers_for, "Alpha")
    rich, empty, legacy = (_client(client, headers, n) for n in (1, 2, 3))
    program = LoyaltyProgram(business_id=business, program_type="hybrid", is_active=True)
    db.add(program); db.flush()
    gold = LoyaltyLevel(program_id=program.id, name="Gold", level_number=2, min_spending=1000)
    db.add(gold); db.flush()
    _relation(db, rich, business, loyalty_points=50, loyalty_cashback=0, loyalty_level_id=gold.id)
    db.add(ClientCashbackBalance(client_id=rich, business_id=business, currency="EUR", balance=Decimal("2.00")))
    db.add(ClientCashbackBalance(client_id=rich, business_id=business, currency="CZK", balance=Decimal("10.50")))
    _relation(db, legacy, business, loyalty_points=0, loyalty_cashback=7)
    db.commit()

    r = client.get("/clients/", headers=headers)
    assert r.status_code == 200, r.text
    loyalty = _loyalty(r.json()["items"])
    assert loyalty[rich] == {"points": 50, "level_name": "Gold", "cashback_balances": [
        {"currency": "CZK", "amount": "10.50", "requires_review": False},
        {"currency": "EUR", "amount": "2.00", "requires_review": False}]}
    assert loyalty[empty] == {"points": 0, "level_name": None, "cashback_balances": []}
    # money of unknown currency stays labelled for review, never added to a wallet
    assert loyalty[legacy]["cashback_balances"] == [{"currency": None, "amount": "7.0", "requires_review": True}]


def test_list_never_shows_a_balance_from_another_salon(client, db, make_user, headers_for):
    headers, business = _salon(client, make_user, headers_for, "Alpha")
    _, other = _salon(client, make_user, headers_for, "Bravo")
    mine = _client(client, headers, 1)
    db.add(ClientBusinessRelation(client_id=mine, business_id=other, loyalty_points=999, loyalty_cashback=999))
    db.add(ClientCashbackBalance(client_id=mine, business_id=other, currency="EUR", balance=Decimal("999.00")))
    db.commit()

    r = client.get("/clients/", headers=headers)
    assert r.status_code == 200, r.text
    assert _loyalty(r.json()["items"])[mine] == {"points": 0, "level_name": None, "cashback_balances": []}
    assert "999" not in r.text


def test_list_reads_balances_for_the_page_not_per_client(client, db, make_user, headers_for):
    headers, business = _salon(client, make_user, headers_for, "Alpha")
    ids = [_client(client, headers, n) for n in range(1, 13)]
    for client_id in ids:
        _relation(db, client_id, business, loyalty_points=1, loyalty_cashback=0)
        db.add(ClientCashbackBalance(client_id=client_id, business_id=business, currency="EUR", balance=Decimal("1.00")))
    db.commit()

    def count(per_page):
        statements = []
        listener = lambda conn, cursor, statement, *args: statements.append(statement)  # noqa: E731
        event.listen(db.get_bind(), "before_cursor_execute", listener)
        try:
            r = client.get("/clients/", params={"per_page": per_page}, headers=headers)
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", listener)
        assert r.status_code == 200, r.text
        assert len(r.json()["items"]) == per_page
        return len(statements)

    assert count(12) == count(2)
