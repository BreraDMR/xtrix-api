"""N3: an owner opens a second salon and switches between their salons.

The account points at the salon the owner works in now; clients, staff and everything else stay with their
salon, so switching changes what the owner sees and nothing else. Staff stay in their own salon.
"""
import pytest


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


def _ids(body):
    rows = body if isinstance(body, list) else body.get("items", [])
    return {row["id"] for row in rows}


@pytest.fixture
def two_salons(client, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    a = _ok(client.post("/businesses/", json={"name": "First Salon", "business_type": "salon"}, headers=h))["id"]
    staff = _ok(client.post("/employees/create-with-user", json={"full_name": "First Staff",
                                                                 "email": "first.staff@example.com"}, headers=h))
    staff = staff.get("employee", staff)
    client_a = _ok(client.post("/clients/", json={"full_name": "First Client", "contact_phone": "+420777000111"},
                               headers=h))["id"]
    b = _ok(client.post("/businesses/", json={"name": "Second Salon", "business_type": "salon"}, headers=h))["id"]
    return {"owner": owner, "h": h, "a": a, "b": b, "staff": staff, "client_a": client_a}


def test_an_owner_opens_a_second_salon_and_works_in_it(client, db, two_salons):
    t = two_salons
    db.refresh(t["owner"])
    assert t["b"] != t["a"] and t["owner"].business_id == t["b"]
    salons = _ok(client.get("/businesses/mine", headers=t["h"]))
    assert [(s["id"], s["active"]) for s in salons] == [(t["a"], False), (t["b"], True)]
    assert _ok(client.get("/businesses/me", headers=t["h"]))["id"] == t["b"]


def test_the_second_salon_starts_empty(client, two_salons):
    t = two_salons
    assert t["client_a"] not in _ids(_ok(client.get("/clients/", headers=t["h"])))
    assert t["staff"]["id"] not in _ids(_ok(client.get("/employees/", headers=t["h"])))
    assert client.get(f"/clients/{t['client_a']}", headers=t["h"]).status_code in (403, 404)


def test_switching_back_shows_the_first_salon_again(client, two_salons):
    t = two_salons
    assert _ok(client.post(f"/businesses/{t['a']}/activate", headers=t["h"]))["id"] == t["a"]
    assert t["client_a"] in _ids(_ok(client.get("/clients/", headers=t["h"])))
    assert t["staff"]["id"] in _ids(_ok(client.get("/employees/", headers=t["h"])))


def test_staff_stay_in_their_salon_when_the_owner_switches(client, db, headers_for, two_salons):
    from app.db.models.employee import Employee
    from app.db.models.user import User
    t = two_salons
    staff_user = db.get(User, db.get(Employee, t["staff"]["id"]).employee_user_id)
    r = client.get(f"/clients/{t['client_a']}", headers=headers_for(staff_user))
    assert r.status_code == 200, r.text[:300]


def test_nobody_switches_into_a_salon_that_is_not_theirs(client, make_user, headers_for, two_salons):
    t = two_salons
    stranger = make_user("business_owner")
    sh = headers_for(stranger)
    own = _ok(client.post("/businesses/", json={"name": "Stranger Salon", "business_type": "salon"}, headers=sh))["id"]
    assert client.post(f"/businesses/{t['a']}/activate", headers=sh).status_code == 404
    assert [s["id"] for s in _ok(client.get("/businesses/mine", headers=sh))] == [own]
    assert client.post(f"/businesses/{own}/activate", headers=t["h"]).status_code == 404
    assert client.post("/businesses/999999/activate", headers=t["h"]).status_code == 404


def test_staff_cannot_open_or_switch_salons(client, db, headers_for, two_salons):
    from app.db.models.employee import Employee
    from app.db.models.user import User
    t = two_salons
    staff_user = db.get(User, db.get(Employee, t["staff"]["id"]).employee_user_id)
    sh = headers_for(staff_user)
    assert client.post("/businesses/", json={"name": "Side Salon", "business_type": "salon"}, headers=sh).status_code == 403
    assert client.post(f"/businesses/{t['b']}/activate", headers=sh).status_code in (403, 404)
