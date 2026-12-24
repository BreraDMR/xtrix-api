"""W53: the "money" section of a role lets a staff member keep the salon's books.

"edit" changes and deletes expenses, keeps the expense categories and the money accounts (open, rename,
transfers, manual entries, bank imports); "view" reads the accounts and statements. "Hide amounts" hides
money whatever the section says. Staff without a role and roles without the section keep the old rule.
"""
from datetime import datetime, timedelta

import pytest

from app.db.models.user import User


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Books Salon", "business_type": "salon",
                                                     "currency": "CZK"}, headers=h))
    body = _ok(client.post("/employees/create-with-user", json={
        "full_name": "Book Keeper", "email": "book.keeper.w53@example.com",
        "permissions": {"can_view_financials": True}}, headers=h))
    employee = body.get("employee", body)
    staff = db.query(User).filter(User.email == "book.keeper.w53@example.com").one()
    cash = _ok(client.post("/businesses/me/accounts", json={"name": "Cash desk", "kind": "cash",
                                                            "payment_methods": ["cash"]}, headers=h))
    return {"h": h, "business": business, "employee": employee, "sh": headers_for(staff), "cash": cash}


def _role(client, salon, role):
    _ok(client.put(f"/employees/{salon['employee']['id']}", json={"role": role}, headers=salon["h"]))


def _custom(client, salon, level, hide_amounts=False):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": f"Money {level} {hide_amounts}", "sections": {"money": level, "visits": "view"},
        "hide_amounts": hide_amounts}, headers=salon["h"]))
    _role(client, salon, role["ref"])


def _expense(client, salon):
    return _ok(client.post("/expenses/", json={
        "business_id": salon["business"]["id"], "amount": 100, "currency": "CZK", "payment_method": "cash",
        "expense_date": (datetime.utcnow() - timedelta(days=1)).isoformat(), "description": "Towels"},
        headers=salon["h"]))


def _codes(client, salon):
    sh, cash = salon["sh"], salon["cash"]
    codes = {
        "accounts": client.get("/businesses/me/accounts", headers=sh).status_code,
        "statement": client.get(f"/businesses/me/accounts/{cash['id']}/statement", headers=sh).status_code,
    }
    r = client.post("/businesses/me/accounts", json={"name": "Bank", "kind": "bank", "payment_methods": ["transfer"]},
                    headers=sh)
    codes["open_account"] = r.status_code
    codes["entry"] = client.post(f"/businesses/me/accounts/{cash['id']}/entries", json={
        "amount": "-10", "reason": "Shortage at closing"}, headers=sh).status_code
    codes["rename"] = client.put(f"/businesses/me/accounts/{cash['id']}", json={"name": "Front desk"},
                                 headers=sh).status_code
    r = client.post("/expenses/categories", json={"name": "Laundry W53"}, headers=sh)
    codes["category"] = r.status_code
    expense = _expense(client, salon)
    codes["edit_expense"] = client.put(f"/expenses/{expense['id']}", json={"description": "Towels, 20 pcs"},
                                       headers=sh).status_code
    codes["delete_expense"] = client.delete(f"/expenses/{expense['id']}", headers=sh).status_code
    return codes


READS = {"accounts", "statement"}


def test_money_edit_keeps_the_books(client, salon):
    _custom(client, salon, "edit")
    codes = _codes(client, salon)
    assert {name: code for name, code in codes.items() if code not in (200, 201)} == {}


def test_the_ready_accountant_role_keeps_the_books(client, salon):
    _role(client, salon, "accountant")
    codes = _codes(client, salon)
    assert codes["open_account"] == 201 and codes["edit_expense"] == 200 and codes["category"] == 200


def test_money_view_reads_the_accounts_only(client, salon):
    _custom(client, salon, "view")
    codes = _codes(client, salon)
    assert {name for name, code in codes.items() if code == 200} == READS
    assert {code for name, code in codes.items() if name not in READS} == {403}


@pytest.mark.parametrize("who", ["no-role", "master", "hide-amounts"])
def test_others_keep_the_old_rule(client, salon, who):
    if who == "master":
        _role(client, salon, "master")
    elif who == "hide-amounts":
        _custom(client, salon, "edit", hide_amounts=True)
    codes = _codes(client, salon)
    assert set(codes.values()) == {403}, codes
