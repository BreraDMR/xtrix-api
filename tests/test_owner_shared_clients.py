"""N3: the shared client base, by choice of each salon.

When two salons of one owner both turn sharing on, the owner working in one of them can find a client of
the other and bring them in. Only the client card is shared: visits, notes, loyalty and consents stay with
the salon where they happened. Salons of different owners never share.
"""
import pytest


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


def _ids(body):
    rows = body if isinstance(body, list) else body.get("items", [])
    return {row["id"] for row in rows}


def share(client, headers, business_id, on=True):
    _ok(client.put(f"/businesses/{business_id}", json={"share_clients": on}, headers=headers))


@pytest.fixture
def chain(client, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    a = _ok(client.post("/businesses/", json={"name": "Chain Centre", "business_type": "salon"}, headers=h))["id"]
    share(client, h, a)
    anna = _ok(client.post("/clients/", json={"full_name": "Anna Shared", "contact_phone": "+420777123456"},
                           headers=h))["id"]
    b = _ok(client.post("/businesses/", json={"name": "Chain North", "business_type": "salon"}, headers=h))["id"]
    return {"owner": owner, "h": h, "a": a, "b": b, "anna": anna}


def found(client, headers, search="Anna"):
    return _ids(_ok(client.get("/businesses/me/shared-clients", params={"search": search}, headers=headers)))


def test_sharing_is_off_until_the_salon_turns_it_on(client, chain):
    assert _ok(client.get("/businesses/me", headers=chain["h"]))["share_clients"] is False
    assert found(client, chain["h"]) == set()
    assert client.post(f"/businesses/me/shared-clients/{chain['anna']}", headers=chain["h"]).status_code == 404


def test_both_salons_sharing_lets_the_owner_bring_a_client_over(client, chain):
    share(client, chain["h"], chain["b"])
    assert found(client, chain["h"]) == {chain["anna"]}

    assert client.post(f"/businesses/me/shared-clients/{chain['anna']}", headers=chain["h"]).status_code == 204

    assert chain["anna"] in _ids(_ok(client.get("/clients/", headers=chain["h"])))
    # already here, so no longer offered; a second link changes nothing
    assert found(client, chain["h"]) == set()
    assert client.post(f"/businesses/me/shared-clients/{chain['anna']}", headers=chain["h"]).status_code == 204


def test_a_salon_that_stops_sharing_is_not_searched(client, chain):
    share(client, chain["h"], chain["b"])
    _ok(client.post(f"/businesses/{chain['a']}/activate", headers=chain["h"]))
    share(client, chain["h"], chain["a"], on=False)
    _ok(client.post(f"/businesses/{chain['b']}/activate", headers=chain["h"]))
    assert found(client, chain["h"]) == set()
    assert client.post(f"/businesses/me/shared-clients/{chain['anna']}", headers=chain["h"]).status_code == 404


def test_another_owner_never_sees_the_chain_clients(client, make_user, headers_for, chain):
    stranger = make_user("business_owner")
    sh = headers_for(stranger)
    own = _ok(client.post("/businesses/", json={"name": "Stranger Shop", "business_type": "salon"}, headers=sh))["id"]
    share(client, sh, own)
    assert found(client, sh) == set()
    assert client.post(f"/businesses/me/shared-clients/{chain['anna']}", headers=sh).status_code == 404


def test_staff_do_not_search_other_salons(client, db, headers_for, chain):
    from app.db.models.employee import Employee
    from app.db.models.user import User
    share(client, chain["h"], chain["b"])
    staff = _ok(client.post("/employees/create-with-user", json={"full_name": "North Staff",
                                                                 "email": "north.staff@example.com"},
                            headers=chain["h"]))
    staff = staff.get("employee", staff)
    staff_user = db.get(User, db.get(Employee, staff["id"]).employee_user_id)
    sh = headers_for(staff_user)
    assert client.get("/businesses/me/shared-clients", params={"search": "Anna"}, headers=sh).status_code == 403
    assert client.post(f"/businesses/me/shared-clients/{chain['anna']}", headers=sh).status_code == 403
