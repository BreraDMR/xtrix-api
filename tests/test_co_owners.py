"""I0: co-owners of a salon and its super owner (decision 25.11).

A salon has several owners with equal rights; one of them, the super owner, alone manages the owners and
pays. The super owner is the salon's recorded owner (`businesses.owner_user_id`); the other owners are
members in `business_owners`. A co-owner is added by e-mail and must already have an owner account.
"""
import pytest


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, make_user, headers_for):
    boss = make_user("business_owner", full_name="Boss Owner", email="boss@example.com")
    h = headers_for(boss)
    business_id = _ok(client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=h))["id"]
    partner = make_user("business_owner", full_name="Partner Owner", email="partner@example.com")
    return {"boss": boss, "h": h, "id": business_id, "partner": partner, "ph": headers_for(partner)}


def _owners(client, headers):
    return {(row["email"], row["is_super"]) for row in _ok(client.get("/businesses/me/owners", headers=headers))}


def test_the_founder_is_the_super_owner(client, salon):
    rows = _ok(client.get("/businesses/me/owners", headers=salon["h"]))
    assert [(r["email"], r["is_super"], r["is_me"]) for r in rows] == [("boss@example.com", True, True)]


def test_the_super_owner_adds_a_co_owner_by_email(client, db, salon):
    r = client.post("/businesses/me/owners", json={"email": "Partner@Example.com"}, headers=salon["h"])
    assert r.status_code == 201, r.text[:300]
    assert _owners(client, salon["h"]) == {("boss@example.com", True), ("partner@example.com", False)}
    # a partner without a salon of their own starts working in this one
    db.refresh(salon["partner"])
    assert salon["partner"].business_id == salon["id"]
    salons = _ok(client.get("/businesses/mine", headers=salon["ph"]))
    assert [(s["id"], s["active"]) for s in salons] == [(salon["id"], True)]
    assert _owners(client, salon["ph"]) == {("boss@example.com", True), ("partner@example.com", False)}


def test_a_co_owner_with_their_own_salon_switches_into_the_shared_one(client, db, salon):
    own = _ok(client.post("/businesses/", json={"name": "Partner Salon", "business_type": "salon"},
                          headers=salon["ph"]))["id"]
    _ok(client.post("/businesses/me/owners", json={"email": "partner@example.com"}, headers=salon["h"]))
    db.refresh(salon["partner"])
    assert salon["partner"].business_id == own
    assert {s["id"] for s in _ok(client.get("/businesses/mine", headers=salon["ph"]))} == {own, salon["id"]}
    assert _ok(client.post(f"/businesses/{salon['id']}/activate", headers=salon["ph"]))["id"] == salon["id"]
    assert _ok(client.get("/businesses/me", headers=salon["ph"]))["id"] == salon["id"]


def test_only_owner_accounts_can_be_added(client, make_user, salon):
    make_user("specialist", email="master@example.com")
    assert client.post("/businesses/me/owners", json={"email": "nobody@example.com"},
                       headers=salon["h"]).status_code == 404
    assert client.post("/businesses/me/owners", json={"email": "master@example.com"},
                       headers=salon["h"]).status_code == 409
    _ok(client.post("/businesses/me/owners", json={"email": "partner@example.com"}, headers=salon["h"]))
    assert client.post("/businesses/me/owners", json={"email": "partner@example.com"},
                       headers=salon["h"]).status_code == 409
    assert client.post("/businesses/me/owners", json={"email": "boss@example.com"},
                       headers=salon["h"]).status_code == 409


def test_only_the_super_owner_manages_owners(client, db, make_user, headers_for, salon):
    from app.db.models.user import User
    _ok(client.post("/businesses/me/owners", json={"email": "partner@example.com"}, headers=salon["h"]))
    make_user("business_owner", email="third@example.com")
    assert client.post("/businesses/me/owners", json={"email": "third@example.com"},
                       headers=salon["ph"]).status_code == 403
    assert client.delete(f"/businesses/me/owners/{salon['boss'].id}", headers=salon["ph"]).status_code == 403
    assert client.post(f"/businesses/me/owners/{salon['partner'].id}/super",
                       headers=salon["ph"]).status_code == 403
    # staff of the salon don't even see the owners; another salon's owner can't touch them
    _ok(client.post("/employees/create-with-user", json={"full_name": "Staff", "email": "staff@example.com"},
                    headers=salon["h"]))
    staff = db.query(User).filter(User.email == "staff@example.com").one()
    assert client.get("/businesses/me/owners", headers=headers_for(staff)).status_code == 403
    stranger = make_user("business_owner")
    sh = headers_for(stranger)
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon"}, headers=sh))
    assert client.delete(f"/businesses/me/owners/{salon['partner'].id}", headers=sh).status_code == 404


def test_removing_a_co_owner_takes_the_salon_away(client, db, salon):
    _ok(client.post("/businesses/me/owners", json={"email": "partner@example.com"}, headers=salon["h"]))
    assert client.delete(f"/businesses/me/owners/{salon['partner'].id}", headers=salon["h"]).status_code == 204
    db.refresh(salon["partner"])
    assert salon["partner"].business_id is None
    assert _ok(client.get("/businesses/mine", headers=salon["ph"])) == []
    assert client.post(f"/businesses/{salon['id']}/activate", headers=salon["ph"]).status_code == 404
    # the super owner can not be removed, not even by themself
    assert client.delete(f"/businesses/me/owners/{salon['boss'].id}", headers=salon["h"]).status_code == 409


def test_the_super_owner_hands_over_and_becomes_a_co_owner(client, db, salon):
    from app.db.models.business import Business
    _ok(client.post("/businesses/me/owners", json={"email": "partner@example.com"}, headers=salon["h"]))
    assert client.post(f"/businesses/me/owners/{salon['partner'].id}/super", headers=salon["h"]).status_code == 200
    db.expire_all()
    assert db.get(Business, salon["id"]).owner_user_id == salon["partner"].id
    assert _owners(client, salon["h"]) == {("boss@example.com", False), ("partner@example.com", True)}
    # now the former boss is an ordinary co-owner
    assert client.delete(f"/businesses/me/owners/{salon['partner'].id}", headers=salon["h"]).status_code == 403
    assert client.post(f"/businesses/me/owners/{salon['boss'].id}/super",
                       headers=salon["h"]).status_code == 403


def test_the_super_owner_pays_for_the_salon(client, salon):
    _ok(client.post("/businesses/me/owners", json={"email": "partner@example.com"}, headers=salon["h"]))
    boss = _ok(client.get("/subscriptions/access", headers=salon["h"]))
    partner = _ok(client.get("/subscriptions/access", headers=salon["ph"]))
    assert boss["can_manage_billing"] is True
    assert partner["can_manage_billing"] is False
    # the co-owner works on the super owner's subscription
    assert partner["crm_mode"] == boss["crm_mode"] == "full"


def test_a_co_owner_works_in_the_salon_like_the_founder(client, salon):
    _ok(client.post("/businesses/me/owners", json={"email": "partner@example.com"}, headers=salon["h"]))
    created = _ok(client.post("/clients/", json={"full_name": "Shared Client", "contact_phone": "+420777555111"},
                              headers=salon["ph"]))["id"]
    assert client.get(f"/clients/{created}", headers=salon["h"]).status_code == 200
    _ok(client.put(f"/businesses/{salon['id']}", json={"description": "From the partner"}, headers=salon["ph"]))
