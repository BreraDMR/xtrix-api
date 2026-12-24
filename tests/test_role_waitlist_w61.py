"""W61: "visits" in a role lets a staff member keep the salon's waitlist.

"view" lists the requests, "edit" also closes them. A role that hides contacts gets them without phone and e-mail.
Staff without a role and roles without the section keep the old rule - 403; another salon's request is a 404.
"""
import pytest

from app.api.crud.crud_waitlist import dedupe_key
from app.db.models.user import User
from app.db.models.waitlist import WaitlistEntry
from tests import test_waitlist
from tests.tenant_world import build_tenant

salon = test_waitlist.salon


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def world(client, db, salon, make_user, headers_for):
    assert test_waitlist._join(client, salon, phone="+420777111222").status_code in (200, 201, 202)
    entry = db.query(WaitlistEntry).filter_by(business_id=salon["business"]["id"]).one()
    staff = _ok(client.post("/employees/create-with-user", headers=salon["headers"], json={
        "full_name": "Desk Staff", "email": "desk.wait@example.com", "phone": "+420717171718",
        "position": "staff", "base_salary": 1000}))
    salon["employee"] = staff.get("employee", staff)
    salon["eh"] = headers_for(db.query(User).filter_by(email="desk.wait@example.com").one())
    other = build_tenant(client, make_user, headers_for, "Bravo", "+42070095")
    day = salon["local_day"]
    foreign = WaitlistEntry(
        business_id=other["business"]["id"], service_id=other["service"]["id"], specialist_id=None,
        full_name="Bravo Guest", email="bravo.wait@example.com", preferred_date_from=day, preferred_date_to=day,
        time_preference="morning", processing_consent=True, status="active",
        dedupe_key=dedupe_key(other["business"]["id"], "bravo.wait@example.com", other["service"]["id"], None, day,
                              day, "morning"))
    db.add(foreign)
    db.commit()
    return salon, entry, foreign


def _role(client, s, role):
    _ok(client.put(f"/employees/{s['employee']['id']}", json={"role": role}, headers=s["headers"]))


def _custom(client, s, hide_contacts=False, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Desk " + " ".join(f"{k}={v}" for k, v in sections.items()) + (" hidden" if hide_contacts else ""),
        "sections": sections, "hide_contacts": hide_contacts}, headers=s["headers"]))
    _role(client, s, role["ref"])


def test_visits_view_lists_the_requests_but_does_not_close_them(client, db, world):
    s, entry, _ = world
    _custom(client, s, visits="view", clients="view", contacts="view")
    items = _ok(client.get("/waitlist", headers=s["eh"]))["items"]
    assert [(row["full_name"], row["phone"]) for row in items] == [("Wait Guest", "+420777111222")]
    assert client.post(f"/waitlist/{entry.id}/cancel", headers=s["eh"]).status_code == 403
    db.refresh(entry)
    assert entry.status == "active"


@pytest.mark.parametrize("role", ["custom", "admin"])
def test_visits_edit_closes_them(client, db, world, role):
    s, entry, _ = world
    if role == "custom":
        _custom(client, s, visits="edit", clients="view", contacts="view")
    else:
        _role(client, s, "admin")
    assert _ok(client.post(f"/waitlist/{entry.id}/cancel", headers=s["eh"]))["status"] == "cancelled"
    db.refresh(entry)
    assert entry.status == "cancelled"


@pytest.mark.parametrize("how", ["hide", "no-contacts"])
def test_hidden_contacts_stay_hidden(client, world, how):
    s, _, _ = world
    if how == "hide":
        _custom(client, s, hide_contacts=True, visits="edit", clients="view", contacts="view")
    else:
        _custom(client, s, visits="edit", clients="view")
    row = _ok(client.get("/waitlist", headers=s["eh"]))["items"][0]
    assert row["full_name"] == "Wait Guest" and row["phone"] is None and row["email"] is None
    closed = _ok(client.post(f"/waitlist/{row['id']}/cancel", headers=s["eh"]))
    assert closed["phone"] is None and closed["email"] is None


def test_another_salon_stays_out_of_reach(client, db, world):
    s, _, foreign = world
    _role(client, s, "admin")
    names = [row["full_name"] for row in _ok(client.get("/waitlist", headers=s["eh"]))["items"]]
    assert names == ["Wait Guest"]
    assert client.post(f"/waitlist/{foreign.id}/cancel", headers=s["eh"]).status_code == 404
    db.refresh(foreign)
    assert foreign.status == "active"


@pytest.mark.parametrize("who", ["no-role", "no-visits"])
def test_others_keep_the_old_rule(client, db, world, who):
    s, entry, _ = world
    if who == "no-visits":
        _custom(client, s, clients="edit", contacts="view")
    assert client.get("/waitlist", headers=s["eh"]).status_code == 403
    assert client.post(f"/waitlist/{entry.id}/cancel", headers=s["eh"]).status_code == 403
    db.refresh(entry)
    assert entry.status == "active"
