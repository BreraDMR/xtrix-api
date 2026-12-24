"""R25 (24.12): one summary across all the owner's salons (I2, PLAN 5).

An owner (or co-owner) of several salons sees, for a period of days in each salon's own time zone, every salon of
theirs side by side: visits (completed, no-shows, cancelled), revenue of completed visits per currency and new
clients, plus the totals per currency. Staff and strangers get nothing.
"""
from datetime import datetime, timedelta

import pytest

from app.db.models.business import Business
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.visit import Visit


def _ok(r):
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _salon(body, salon_id):
    return next(s for s in body["salons"] if s["id"] == salon_id)


@pytest.fixture
def world(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    a = client.post("/businesses/", json={"name": "Summary A", "business_type": "salon"}, headers=h).json()["id"]
    cl = client.post("/clients/", json={"full_name": "Sum Client", "contact_phone": "+420777500111"},
                     headers=h).json()["id"]
    b = client.post("/businesses/", json={"name": "Summary B", "business_type": "salon"}, headers=h).json()["id"]
    db.get(Business, a).timezone = "Europe/Prague"
    db.get(Business, b).timezone = "UTC"
    db.add(ClientBusinessRelation(client_id=cl, business_id=b, created_at=datetime(2026, 12, 10, 12, 0)))
    db.query(ClientBusinessRelation).filter_by(client_id=cl, business_id=a).update(
        {"created_at": datetime(2026, 11, 1, 12, 0)})

    def visit(biz, start, status, price=100, currency="CZK"):
        db.add(Visit(client_id=cl, specialist_id=owner.id, business_id=biz, date_start=start,
                     date_end=start + timedelta(minutes=30), price=price, status=status, currency_snapshot=currency))

    visit(a, datetime(2026, 12, 10, 9, 0), "completed", 500)
    visit(a, datetime(2026, 12, 11, 9, 0), "completed", 300)
    visit(a, datetime(2026, 12, 11, 10, 0), "completed", 20, "EUR")
    visit(a, datetime(2026, 12, 12, 9, 0), "no_show")
    visit(a, datetime(2026, 12, 13, 9, 0), "cancelled")
    visit(a, datetime(2026, 12, 14, 9, 0), "planned")
    # 1 Dec 00:30 in Prague is still 30 Nov in UTC: inside the period for salon A
    visit(a, datetime(2026, 11, 30, 23, 30), "completed", 100)
    # 30 Nov in salon B (UTC): outside
    visit(b, datetime(2026, 11, 30, 22, 0), "completed", 999)
    visit(b, datetime(2026, 12, 15, 9, 0), "completed", 50, "EUR")
    deleted = Visit(client_id=cl, specialist_id=owner.id, business_id=b, date_start=datetime(2026, 12, 15, 10, 0),
                    date_end=datetime(2026, 12, 15, 11, 0), price=70, status="completed", currency_snapshot="EUR",
                    deleted_at=datetime(2026, 12, 16))
    db.add(deleted)
    db.commit()
    return {"owner": owner, "h": h, "a": a, "b": b, "client": cl}


PERIOD = {"date_from": "2026-12-01", "date_to": "2026-12-31"}


def test_each_salon_of_the_owner_side_by_side(client, world):
    body = _ok(client.get("/analytics/salons-summary", params=PERIOD, headers=world["h"]))
    assert (body["date_from"], body["date_to"]) == ("2026-12-01", "2026-12-31")
    assert [s["id"] for s in body["salons"]] == [world["a"], world["b"]]
    a = _salon(body, world["a"])
    assert a["name"] == "Summary A" and a["active"] is False
    assert a["visits"] == {"total": 6, "completed": 4, "no_show": 1, "cancelled": 1}
    assert a["revenue"] == [{"currency": "CZK", "amount": "900.00"}, {"currency": "EUR", "amount": "20.00"}]
    assert a["new_clients"] == 0
    b = _salon(body, world["b"])
    assert b["active"] is True
    assert b["visits"] == {"total": 1, "completed": 1, "no_show": 0, "cancelled": 0}
    assert b["revenue"] == [{"currency": "EUR", "amount": "50.00"}]
    assert b["new_clients"] == 1


def test_totals_add_up_per_currency(client, world):
    totals = _ok(client.get("/analytics/salons-summary", params=PERIOD, headers=world["h"]))["totals"]
    assert totals["visits"] == {"total": 7, "completed": 5, "no_show": 1, "cancelled": 1}
    assert totals["revenue"] == [{"currency": "CZK", "amount": "900.00"}, {"currency": "EUR", "amount": "70.00"}]
    assert totals["new_clients"] == 1


def test_a_co_owner_sees_the_salons_they_co_own(client, db, make_user, headers_for, world):
    from app.db.models.business_owner import BusinessOwner
    co = make_user("business_owner")
    db.add(BusinessOwner(business_id=world["a"], user_id=co.id))
    db.commit()
    body = _ok(client.get("/analytics/salons-summary", params=PERIOD, headers=headers_for(co)))
    assert world["a"] in [s["id"] for s in body["salons"]]
    assert world["b"] not in [s["id"] for s in body["salons"]]


def test_strangers_see_only_their_own_salon(client, make_user, headers_for, world):
    stranger = make_user("business_owner")
    sh = headers_for(stranger)
    own = client.post("/businesses/", json={"name": "Elsewhere", "business_type": "salon"}, headers=sh).json()["id"]
    body = _ok(client.get("/analytics/salons-summary", params=PERIOD, headers=sh))
    assert [s["id"] for s in body["salons"]] == [own]
    assert body["salons"][0]["revenue"] == []


def test_staff_get_no_summary(client, db, headers_for, world):
    from app.db.models.employee import Employee
    from app.db.models.user import User
    client.post(f"/businesses/{world['a']}/activate", headers=world["h"])
    staff = client.post("/employees/create-with-user", json={"full_name": "Sum Staff",
                                                             "email": "sum.staff@example.com"}, headers=world["h"])
    body = staff.json()
    emp_id = body.get("employee", body)["id"]
    staff_user = db.get(User, db.get(Employee, emp_id).employee_user_id)
    r = client.get("/analytics/salons-summary", params=PERIOD, headers=headers_for(staff_user))
    assert r.status_code == 403


def test_the_period_is_checked(client, world):
    h = world["h"]
    assert client.get("/analytics/salons-summary", params={"date_from": "2026-12-31", "date_to": "2026-12-01"},
                      headers=h).status_code == 422
    assert client.get("/analytics/salons-summary", params={"date_from": "2025-01-01", "date_to": "2026-12-31"},
                      headers=h).status_code == 422


def test_without_a_period_the_last_30_days(client, world):
    body = _ok(client.get("/analytics/salons-summary", headers=world["h"]))
    start, end = datetime.fromisoformat(body["date_from"]), datetime.fromisoformat(body["date_to"])
    assert (end - start).days == 29


def test_deleted_clients_are_not_new(client, db, world):
    db.get(Client, world["client"]).deleted_at = datetime(2026, 12, 20)
    db.commit()
    body = _ok(client.get("/analytics/salons-summary", params=PERIOD, headers=world["h"]))
    assert _salon(body, world["b"])["new_clients"] == 0
