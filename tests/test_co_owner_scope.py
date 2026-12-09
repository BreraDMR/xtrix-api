"""I0, second step: a co-owner works with the salon's staff and services like its founder.

Staff rows and services are keyed by an owner's id; in a shared salon that is the super owner's. A co-owner
reaches them through the salon they work in, also while the super owner works in another salon of theirs.
"""
import pytest


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


def _ids(body):
    rows = body if isinstance(body, list) else body.get("items", [])
    return {row["id"] for row in rows}


@pytest.fixture
def shared(client, make_user, headers_for):
    boss = make_user("business_owner", email="boss@example.com")
    h = headers_for(boss)
    salon = _ok(client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=h))["id"]
    body = _ok(client.post("/employees/create-with-user", json={"full_name": "Boss Staff",
                                                                "email": "boss.staff@example.com"}, headers=h))
    staff = body.get("employee", body)
    service = _ok(client.post("/services/", json={"name": "Haircut", "duration_minutes": 30, "price": 20,
                                                  "specialist_id": boss.id}, headers=h))["id"]
    partner = make_user("business_owner", email="partner@example.com")
    _ok(client.post("/businesses/me/owners", json={"email": "partner@example.com"}, headers=h))
    return {"boss": boss, "h": h, "salon": salon, "staff": staff, "service": service,
            "partner": partner, "ph": headers_for(partner)}


@pytest.fixture(params=["boss here", "boss elsewhere"])
def world(request, client, shared):
    if request.param == "boss elsewhere":
        # the super owner opens a salon of their own and works there now
        _ok(client.post("/businesses/", json={"name": "Boss Two", "business_type": "salon"}, headers=shared["h"]))
    return shared


def test_a_co_owner_sees_the_salons_staff(client, world):
    assert world["staff"]["id"] in _ids(_ok(client.get("/employees/", headers=world["ph"])))
    assert _ok(client.get(f"/employees/{world['staff']['id']}", headers=world["ph"]))["id"] == world["staff"]["id"]


def test_staff_hired_by_a_co_owner_belong_to_the_salon(client, db, world):
    from app.db.models.employee import Employee
    body = _ok(client.post("/employees/create-with-user", json={"full_name": "Partner Staff",
                                                                "email": "partner.staff@example.com"},
                           headers=world["ph"]))
    hired = db.get(Employee, body.get("employee", body)["id"])
    assert hired.business_id == world["salon"]
    assert hired.business_owner_id == world["boss"].id
    # the founder sees them once back in the salon
    _ok(client.post(f"/businesses/{world['salon']}/activate", headers=world["h"]))
    assert hired.id in _ids(_ok(client.get("/employees/", headers=world["h"])))


def test_a_co_owner_changes_the_salons_staff(client, world):
    r = client.put(f"/employees/{world['staff']['id']}", json={"position": "Senior"}, headers=world["ph"])
    assert r.status_code == 200, r.text[:300]
    assert r.json()["position"] == "Senior"


def test_a_co_owner_sees_and_adds_services(client, world):
    assert world["service"] in _ids(_ok(client.get("/services/", headers=world["ph"])))
    new = _ok(client.post("/services/", json={"name": "Colour", "duration_minutes": 60, "price": 50,
                                              "specialist_id": world["partner"].id}, headers=world["ph"]))["id"]
    _ok(client.post(f"/businesses/{world['salon']}/activate", headers=world["h"]))
    assert new in _ids(_ok(client.get("/services/", headers=world["h"])))


def test_a_removed_co_owner_loses_the_staff(client, world):
    _ok(client.post(f"/businesses/{world['salon']}/activate", headers=world["h"]))
    assert client.delete(f"/businesses/me/owners/{world['partner'].id}", headers=world["h"]).status_code == 204
    r = client.get(f"/employees/{world['staff']['id']}", headers=world["ph"])
    assert r.status_code in (403, 404)
