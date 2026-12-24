"""W51: the "payroll" section of a role lets an accountant pay the salon's staff.

View: the staff list, their calculations, lines, payments, rules and payroll settings. Edit: calculate, change,
add bonuses and payments, keep rules and schemes. Nobody changes their own pay. Hiring, firing and staff rights
stay the owner's. Staff without a role, and roles without the section, keep the old rule (403).
"""
import pytest

from app.db.models.user import User

PERIOD = {"period_start": "2026-10-01T00:00:00Z", "period_end": "2026-11-01T00:00:00Z"}


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


def _hire(client, db, h, name, email):
    body = _ok(client.post("/employees/create-with-user", json={"full_name": name, "email": email}, headers=h))
    return body.get("employee", body), db.query(User).filter(User.email == email).one()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    _ok(client.post("/businesses/", json={"name": "Payroll Salon", "business_type": "salon"}, headers=h))
    accountant, accountant_user = _hire(client, db, h, "Acc Ountant", "acc.ountant@example.com")
    other, _ = _hire(client, db, h, "Other Master", "other.master@example.com")
    return {"h": h, "me": accountant, "other": other, "sh": headers_for(accountant_user)}


def _role(client, salon, role):
    _ok(client.put(f"/employees/{salon['me']['id']}", json={"role": role}, headers=salon["h"]))


def _reads(client, salon):
    sh, other = salon["sh"], salon["other"]["id"]
    return {
        "staff": client.get("/employees/", headers=sh).status_code,
        "one": client.get(f"/employees/{other}", headers=sh).status_code,
        "history": client.get(f"/employees/{other}/salary/history", headers=sh).status_code,
        "rules": client.get("/payroll/rules", headers=sh).status_code,
        "schemes": client.get(f"/employees/{other}/payroll-schemes", headers=sh).status_code,
        "settings": client.get("/businesses/me/payroll-settings", headers=sh).status_code,
    }


def _writes(client, salon):
    sh, other = salon["sh"], salon["other"]["id"]
    return {
        "calculate": client.post(f"/employees/{other}/salary/calculate", json=PERIOD, headers=sh).status_code,
        "settings": client.put("/businesses/me/payroll-settings", json={}, headers=sh).status_code,
    }


def test_without_a_role_payroll_stays_the_owners(client, salon):
    assert set(_reads(client, salon).values()) == {403}
    assert set(_writes(client, salon).values()) == {403}


def test_a_master_role_has_no_payroll(client, salon):
    _role(client, salon, "master")
    assert set(_reads(client, salon).values()) == {403}


def test_an_accountant_pays_the_others(client, salon):
    _role(client, salon, "accountant")
    assert set(_reads(client, salon).values()) == {200}
    names = [row["employee_user"]["full_name"] for row in client.get("/employees/", headers=salon["sh"]).json()]
    assert "Other Master" in names
    assert set(_writes(client, salon).values()) == {200}
    salary = _ok(client.get(f"/employees/{salon['other']['id']}/salary/history", headers=salon["sh"]))[0]
    bonus = client.post(f"/employees/{salon['other']['id']}/salary/{salary['id']}/adjustments",
                        json={"type": "bonus", "amount": 100, "description": "Good month"}, headers=salon["sh"])
    assert bonus.status_code in (200, 201), bonus.text[:300]


def test_nobody_changes_their_own_pay(client, salon):
    _role(client, salon, "accountant")
    me = salon["me"]["id"]
    assert client.post(f"/employees/{me}/salary/calculate", json=PERIOD, headers=salon["sh"]).status_code == 403
    owners = _ok(client.post(f"/employees/{me}/salary/calculate", json=PERIOD, headers=salon["h"]))
    sh = salon["sh"]
    assert client.get(f"/employees/{me}/salary/{owners['id']}", headers=sh).status_code == 200
    assert client.put(f"/employees/{me}/salary/{owners['id']}", json={"notes": "mine"}, headers=sh).status_code == 403
    assert client.post(f"/employees/{me}/salary/{owners['id']}/adjustments",
                       json={"type": "bonus", "amount": 1000, "description": "self"}, headers=sh).status_code == 403


def test_view_reads_but_does_not_pay(client, salon):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Payroll reader", "sections": {"payroll": "view", "visits": "view"}}, headers=salon["h"]))
    _role(client, salon, role["ref"])
    assert set(_reads(client, salon).values()) == {200}
    assert set(_writes(client, salon).values()) == {403}


def test_hiring_and_staff_rights_stay_the_owners(client, salon):
    _role(client, salon, "accountant")
    sh = salon["sh"]
    assert client.post("/employees/create-with-user", json={"full_name": "New One", "email": "new.one@example.com"},
                       headers=sh).status_code == 403
    assert client.put(f"/employees/{salon['other']['id']}", json={"role": "admin"}, headers=sh).status_code == 403
    assert client.delete(f"/employees/{salon['other']['id']}", headers=sh).status_code == 403
