"""W54: the "reports" section of a role shows a staff member the salon's analytics, not only their own numbers.

"view" and above: the numbers of the whole salon (or of one of its masters), the cohorts, forecast, services and
masters, insights, benchmarks and the staff load. Money stays behind the money access ("money" at view, amounts
not hidden). Staff without a role keep their own numbers; roles without the section keep the 403 of I1.
"""
from datetime import timedelta

import pytest

from app.api.core.clock import utcnow
from app.db.models.user import User


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    _ok(client.post("/businesses/", json={"name": "Reports Salon", "business_type": "salon", "currency": "CZK"},
                    headers=h))
    reader = _ok(client.post("/employees/create-with-user", json={
        "full_name": "Report Reader", "email": "report.reader.w54@example.com", "base_salary": 0,
        "permissions": {"can_view_financials": True}}, headers=h))
    master = _ok(client.post("/employees/create-with-user", json={
        "full_name": "Busy Master", "email": "busy.master.w54@example.com", "base_salary": 0}, headers=h))
    master_user = db.get(User, master["employee_user_id"])
    customer = _ok(client.post("/clients/", json={"full_name": "Report Client"}, headers=h))
    service = _ok(client.post("/services/", json={"name": "Report Cut", "price": 500, "duration_minutes": 30,
                                                  "specialist_id": master_user.id}, headers=h))
    start = (utcnow() + timedelta(hours=3)).replace(minute=0, second=0, microsecond=0)
    _ok(client.post("/visits/", json={"client_id": customer["id"], "specialist_id": master_user.id,
                                      "date_start": start.isoformat(), "service_id": service["id"],
                                      "status": "completed", "payment_method": "cash"}, headers=h))
    stranger = make_user("specialist")
    return {"h": h, "reader": reader, "rh": headers_for(db.get(User, reader["employee_user_id"])),
            "master_id": master_user.id, "stranger_id": stranger.id}


def _role(client, salon, role):
    _ok(client.put(f"/employees/{salon['reader']['id']}", json={"role": role}, headers=salon["h"]))


def _custom(client, salon, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Reports " + " ".join(f"{k}={v}" for k, v in sections.items()),
        "sections": {"visits": "view", **sections}}, headers=salon["h"]))
    _role(client, salon, role["ref"])


def _visits(client, salon, **params):
    return client.get("/analytics/visits/statistics", params=params, headers=salon["rh"])


SALON_WIDE = ["/analytics/retention/cohorts", "/analytics/forecast?forecast_type=visits",
              "/analytics/staff-load?date_from=2026-12-01&date_to=2026-12-31"]
MONEY = ["/analytics/forecast?forecast_type=revenue", "/analytics/services-specialists", "/analytics/insights",
         "/analytics/benchmarks"]


def test_reports_view_sees_the_whole_salon(client, salon):
    _custom(client, salon, reports="view")
    assert _ok(_visits(client, salon))["total_visits"] == 1
    assert _ok(_visits(client, salon, specialist_id=salon["master_id"]))["total_visits"] == 1
    assert _visits(client, salon, specialist_id=salon["stranger_id"]).status_code == 403
    for path in SALON_WIDE:
        assert client.get(path, headers=salon["rh"]).status_code == 200, path
    # money stays behind the money section
    for path in MONEY + ["/analytics/financial/report"]:
        assert client.get(path, headers=salon["rh"]).status_code == 403, path


def test_the_ready_readonly_role_reads_the_salon_money(client, salon):
    _role(client, salon, "readonly")
    report = _ok(client.get("/analytics/financial/report", headers=salon["rh"]))
    assert report["total_revenue"] == 500
    for path in SALON_WIDE + MONEY:
        assert client.get(path, headers=salon["rh"]).status_code == 200, path


def test_hidden_amounts_keep_the_money_closed(client, salon):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Reports hidden", "sections": {"reports": "view", "money": "view"}, "hide_amounts": True},
        headers=salon["h"]))
    _role(client, salon, role["ref"])
    assert _ok(_visits(client, salon))["total_visits"] == 1
    for path in MONEY:
        assert client.get(path, headers=salon["rh"]).status_code == 403, path


def test_staff_without_a_role_keep_their_own_numbers(client, salon):
    assert _ok(_visits(client, salon))["total_visits"] == 0
    for path in SALON_WIDE:
        assert client.get(path, headers=salon["rh"]).status_code == 403, path


def test_a_role_without_reports_keeps_the_403(client, salon):
    _role(client, salon, "master")
    assert _visits(client, salon).status_code == 403
    for path in SALON_WIDE:
        assert client.get(path, headers=salon["rh"]).status_code == 403, path
