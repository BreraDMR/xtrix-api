"""I1, second step: the sections a role leaves closed are closed for the staff member.

Only a role narrows: staff without a role work exactly as before. Export, reports and stock follow their
sections; "hide amounts" hides money like the old "no financials" flag.
"""
import pytest

from app.db.models.user import User


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    _ok(client.post("/businesses/", json={"name": "Sections Salon", "business_type": "salon"}, headers=h))
    body = _ok(client.post("/employees/create-with-user", json={
        "full_name": "Staff Two", "email": "staff.two@example.com",
        "permissions": {"can_view_financials": True}}, headers=h))
    employee = body.get("employee", body)
    staff = db.query(User).filter(User.email == "staff.two@example.com").one()
    return {"h": h, "employee": employee, "sh": headers_for(staff)}


def _role(client, salon, role):
    _ok(client.put(f"/employees/{salon['employee']['id']}", json={"role": role}, headers=salon["h"]))


def _codes(client, salon):
    sh = salon["sh"]
    return {
        "export": client.get("/clients/export/csv", headers=sh).status_code,
        "visits_export": client.get("/visits/export/csv", headers=sh).status_code,
        "reports": client.get("/analytics/visits/statistics", headers=sh).status_code,
        "stock_read": client.get("/products/", headers=sh).status_code,
        # an empty body: 422 once through the door, 403 when the role keeps the door shut
        "stock_write": client.post("/products/usage", json={}, headers=sh).status_code,
        "money": client.get("/analytics/clients/statistics", headers=sh).status_code,
    }


def test_without_a_role_nothing_changes(client, salon):
    codes = _codes(client, salon)
    assert codes["export"] == 200 and codes["visits_export"] == 200 and codes["reports"] == 200
    assert codes["stock_read"] == 200 and codes["stock_write"] != 403 and codes["money"] == 200


def test_a_master_has_no_export_reports_or_stock_changes(client, salon):
    _role(client, salon, "master")
    codes = _codes(client, salon)
    assert codes["export"] == 403 and codes["visits_export"] == 403 and codes["reports"] == 403
    assert codes["stock_read"] == 200 and codes["stock_write"] == 403
    assert codes["money"] == 403


def test_an_accountant_exports_and_reads_reports(client, salon):
    _role(client, salon, "accountant")
    codes = _codes(client, salon)
    assert codes["export"] == 200 and codes["visits_export"] == 200 and codes["reports"] == 200
    assert codes["money"] == 200 and codes["stock_write"] == 403


def test_read_only_sees_reports_but_exports_nothing(client, salon):
    _role(client, salon, "readonly")
    codes = _codes(client, salon)
    assert codes["reports"] == 200 and codes["export"] == 403 and codes["stock_read"] == 200
    assert codes["stock_write"] == 403


def test_hide_amounts_hides_money_even_with_the_money_section(client, salon):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Quiet money", "sections": {"money": "edit", "reports": "view", "visits": "edit"},
        "hide_amounts": True}, headers=salon["h"]))
    _role(client, salon, role["ref"])
    codes = _codes(client, salon)
    assert codes["money"] == 403 and codes["reports"] == 200
    mine = _ok(client.get("/businesses/me/roles/mine", headers=salon["sh"]))
    assert mine["hide_amounts"] is True
