"""I3: the salon's money accounts - cash desk, bank, card terminal.

An account has a currency, an opening balance on a date and the payment methods that land on it. Its
balance is the opening balance, the completed visits and expenses paid by its methods since that date
(read from the visits and expenses themselves, never copied) and its own entries: transfers and manual
income or outgoings with a reason.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Money Salon", "business_type": "salon",
                                                     "currency": "CZK"}, headers=h))
    customer = _ok(client.post("/clients/", json={"full_name": "Paying Client", "contact_phone": "+420777321654"},
                               headers=h))
    return {"owner": owner, "h": h, "business": business, "client": customer}


def _visit(client, salon, days_ago, **fields):
    start = (datetime.utcnow() - timedelta(days=days_ago)).replace(microsecond=0, second=0)
    body = {"client_id": salon["client"]["id"], "specialist_id": salon["owner"].id,
            "date_start": start.isoformat(), "date_end": (start + timedelta(hours=1)).isoformat(),
            "service_name": "Haircut", **fields}
    return _ok(client.post("/visits/", json=body, headers=salon["h"]))


def _expense(client, salon, amount, method, days_ago=1):
    return _ok(client.post("/expenses/", json={
        "business_id": salon["business"]["id"], "amount": amount, "currency": "CZK", "payment_method": method,
        "expense_date": (datetime.utcnow() - timedelta(days=days_ago)).isoformat(), "description": "Towels"},
        headers=salon["h"]))


def _account(client, salon, name, kind, methods, opening="0", since_days=30, currency=None):
    body = {"name": name, "kind": kind, "payment_methods": methods, "opening_balance": opening,
            "opening_date": (datetime.utcnow() - timedelta(days=since_days)).date().isoformat()}
    if currency:
        body["currency"] = currency
    return client.post("/businesses/me/accounts", json=body, headers=salon["h"])


def _balance(client, salon, account_id):
    return Decimal(_ok(client.get(f"/businesses/me/accounts/{account_id}", headers=salon["h"]))["balance"])


def test_accounts_take_the_salon_currency_and_one_account_per_method(client, salon):
    cash = _ok(_account(client, salon, "Cash desk", "cash", ["cash"], opening="1000"))
    assert cash["currency"] == "CZK" and Decimal(cash["balance"]) == Decimal("1000")
    assert _account(client, salon, "Second desk", "cash", ["cash"]).status_code == 409
    assert _account(client, salon, "Odd", "cash", ["bitcoin"]).status_code == 422
    assert _account(client, salon, "Odd", "safe", ["card"]).status_code == 422
    listed = _ok(client.get("/businesses/me/accounts", headers=salon["h"]))
    assert [row["name"] for row in listed] == ["Cash desk"]


def test_completed_visits_and_expenses_land_on_the_account_of_their_method(client, salon):
    cash = _ok(_account(client, salon, "Cash desk", "cash", ["cash"], opening="1000"))
    card = _ok(_account(client, salon, "Terminal", "card", ["card"]))
    _visit(client, salon, 2, price=500, status="completed", payment_method="cash")
    _visit(client, salon, 3, price=300, status="completed", payment_method="card")
    _visit(client, salon, 1, price=999, status="planned", payment_method="cash")       # not paid yet
    _visit(client, salon, 60, price=777, status="completed", payment_method="cash")    # before the opening date
    _expense(client, salon, 120, "cash")
    assert _balance(client, salon, cash["id"]) == Decimal("1380")
    assert _balance(client, salon, card["id"]) == Decimal("300")


def test_transfers_and_manual_entries(client, salon):
    cash = _ok(_account(client, salon, "Cash desk", "cash", ["cash"], opening="1000"))
    bank = _ok(_account(client, salon, "Bank", "bank", ["transfer"]))
    euro = _ok(_account(client, salon, "Euro bank", "bank", [], currency="EUR"))
    moved = client.post("/businesses/me/accounts/transfers", json={
        "from_account_id": cash["id"], "to_account_id": bank["id"], "amount": "400", "note": "To the bank"},
        headers=salon["h"])
    assert moved.status_code == 201, moved.text
    assert _balance(client, salon, cash["id"]) == Decimal("600")
    assert _balance(client, salon, bank["id"]) == Decimal("400")
    # no currency exchange here, and not onto itself
    assert client.post("/businesses/me/accounts/transfers", json={
        "from_account_id": cash["id"], "to_account_id": euro["id"], "amount": "10"}, headers=salon["h"]).status_code == 422
    assert client.post("/businesses/me/accounts/transfers", json={
        "from_account_id": cash["id"], "to_account_id": cash["id"], "amount": "10"}, headers=salon["h"]).status_code == 422
    entry = client.post(f"/businesses/me/accounts/{cash['id']}/entries", json={
        "amount": "-50.50", "reason": "Shortage at closing"}, headers=salon["h"])
    assert entry.status_code == 201, entry.text
    assert client.post(f"/businesses/me/accounts/{cash['id']}/entries", json={
        "amount": "10", "reason": ""}, headers=salon["h"]).status_code == 422
    assert _balance(client, salon, cash["id"]) == Decimal("549.50")


def test_the_statement_lists_every_movement_with_running_balance(client, salon):
    cash = _ok(_account(client, salon, "Cash desk", "cash", ["cash"], opening="100"))
    _visit(client, salon, 3, price=500, status="completed", payment_method="cash")
    _expense(client, salon, 120, "cash", days_ago=2)
    _ok(client.post(f"/businesses/me/accounts/{cash['id']}/entries", json={"amount": "30", "reason": "Found"},
                    headers=salon["h"]))
    body = _ok(client.get(f"/businesses/me/accounts/{cash['id']}/statement", headers=salon["h"]))
    assert Decimal(body["opening_balance"]) == Decimal("100")
    assert [row["kind"] for row in body["lines"]] == ["visit", "expense", "entry"]
    assert [Decimal(row["amount"]) for row in body["lines"]] == [Decimal("500"), Decimal("-120"), Decimal("30")]
    assert Decimal(body["lines"][-1]["balance"]) == Decimal("510") == Decimal(body["closing_balance"])


def test_only_owners_of_this_salon(client, db, make_user, headers_for, salon):
    from app.db.models.user import User
    cash = _ok(_account(client, salon, "Cash desk", "cash", ["cash"]))
    _ok(client.post("/employees/create-with-user", json={"full_name": "Staff", "email": "staff.money@example.com"},
                    headers=salon["h"]))
    staff = db.query(User).filter(User.email == "staff.money@example.com").one()
    assert client.get("/businesses/me/accounts", headers=headers_for(staff)).status_code == 403
    other = make_user("business_owner")
    oh = headers_for(other)
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon", "currency": "CZK"}, headers=oh))
    assert client.get(f"/businesses/me/accounts/{cash['id']}", headers=oh).status_code == 404
    mine = _ok(client.post("/businesses/me/accounts", json={"name": "Mine", "kind": "cash", "payment_methods": []},
                           headers=oh))
    assert client.post("/businesses/me/accounts/transfers", json={
        "from_account_id": mine["id"], "to_account_id": cash["id"], "amount": "1"}, headers=oh).status_code == 404


def test_a_tip_lands_on_the_account_of_the_visit_payment_method(client, salon):
    """The tip is paid with the visit: it is money of the same account, on its own statement line."""
    _ok(client.put("/businesses/me/payroll-settings", json={"tips_enabled": True}, headers=salon["h"]))
    cash = _ok(_account(client, salon, "Cash desk", "cash", ["cash"], opening="100"))
    card = _ok(_account(client, salon, "Terminal", "card", ["card"]))
    paid = _visit(client, salon, 3, price=500, status="completed", payment_method="cash")
    _ok(client.put(f"/visits/{paid['id']}/tip", json={"amount": 50.5}, headers=salon["h"]))
    planned = _visit(client, salon, 1, price=300, status="planned", payment_method="card")
    _ok(client.put(f"/visits/{planned['id']}/tip", json={"amount": 20}, headers=salon["h"]))   # not paid yet
    assert _balance(client, salon, cash["id"]) == Decimal("650.50")
    assert _balance(client, salon, card["id"]) == Decimal("0")
    body = _ok(client.get(f"/businesses/me/accounts/{cash['id']}/statement", headers=salon["h"]))
    assert [(row["kind"], row["ref_id"], Decimal(row["amount"])) for row in body["lines"]] == [
        ("visit", paid["id"], Decimal("500")), ("tip", paid["id"], Decimal("50.50"))]
