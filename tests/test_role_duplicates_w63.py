"""W63: "clients: edit" in a role lets a staff member find and merge the salon's duplicate clients.

The list, preview, merge, journal and undo open together - a merge rewrites the salon's records and the undo puts
them back. A role that hides contacts gets the cards without phone and e-mail. Staff limited to assigned clients,
staff without a role, "clients: view" and roles without the section keep the old rule - 403; another salon's
client or merge is a 404.
"""
import pytest

from app.db.models.user import User
from tests import test_client_merge as base
from tests.test_client_duplicates import _local_phone

DUPS = "/businesses/me/client-duplicates"


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def world(client, db, make_user, headers_for):
    salon, keep, dup = base._world(client, db, make_user, headers_for, "Roledup")
    # a third card with the kept phone written locally (as an import does), so the list has a group
    twin = base._client(client, salon, full_name="Twin Kate")
    _local_phone(db, twin, "777300400")
    staff = _ok(client.post("/employees/create-with-user", headers=salon["headers"], json={
        "full_name": "Desk Staff", "email": "desk.dups@example.com", "phone": "+420717171720",
        "position": "staff", "base_salary": 1000}))
    salon["employee"] = staff.get("employee", staff)
    salon["eh"] = headers_for(db.query(User).filter_by(email="desk.dups@example.com").one())
    other = base._salon(client, make_user, headers_for, "Roledupother")
    foreign = base._client(client, other, full_name="Foreign Kate", contact_phone="+420777300400")
    return salon, keep, dup, twin, other, foreign


def _role(client, s, role):
    _ok(client.put(f"/employees/{s['employee']['id']}", json={"role": role}, headers=s["headers"]))


def _custom(client, s, hide_contacts=False, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Desk " + " ".join(f"{k}={v}" for k, v in sections.items()) + (" hidden" if hide_contacts else ""),
        "sections": sections, "hide_contacts": hide_contacts}, headers=s["headers"]))
    _role(client, s, role["ref"])


@pytest.mark.parametrize("role", ["custom", "admin", "master"])
def test_clients_edit_finds_merges_and_undoes(client, world, role):
    s, keep, dup, twin, _, _ = world
    if role == "custom":
        _custom(client, s, clients="edit", contacts="view")
    else:
        _role(client, s, role)
    groups = _ok(client.get(DUPS, headers=s["eh"]))
    phone = next(g for g in groups if g["reason"] == "phone")
    assert {c["id"] for c in phone["clients"]} == {keep, twin}
    assert {c["contact_phone"] for c in phone["clients"]} == {"+420777300400", "777300400"}
    preview = _ok(client.get(f"{DUPS}/preview", params={"keep": keep, "merge": dup}, headers=s["eh"]))
    assert preview["merge"]["contact_email"] == "roledup.dup@example.com"
    merged = _ok(client.post(f"{DUPS}/merge", json={"keep": keep, "merge": dup}, headers=s["eh"]))
    assert [m["id"] for m in _ok(client.get(f"{DUPS}/merges", headers=s["eh"]))] == [merged["id"]]
    assert _ok(client.post(f"{DUPS}/merges/{merged['id']}/undo", headers=s["eh"]))["undone_at"]


@pytest.mark.parametrize("how", ["hide", "no-contacts"])
def test_hidden_contacts_stay_hidden(client, world, how):
    s, keep, dup, _, _, _ = world
    if how == "hide":
        _custom(client, s, hide_contacts=True, clients="edit", contacts="view")
    else:
        _custom(client, s, clients="edit")
    for group in _ok(client.get(DUPS, headers=s["eh"])):
        assert all(c["contact_phone"] is None and c["contact_email"] is None for c in group["clients"])
    preview = _ok(client.get(f"{DUPS}/preview", params={"keep": keep, "merge": dup}, headers=s["eh"]))
    assert preview["keep"]["contact_phone"] is None and preview["merge"]["contact_email"] is None
    assert preview["contacts_to_add"] == []


def test_another_salon_stays_out_of_reach(client, world):
    s, keep, _, _, other, foreign = world
    _role(client, s, "admin")
    ids = {c["id"] for g in _ok(client.get(DUPS, headers=s["eh"])) for c in g["clients"]}
    assert foreign not in ids
    assert client.post(f"{DUPS}/merge", json={"keep": keep, "merge": foreign}, headers=s["eh"]).status_code == 404
    theirs = base._client(client, other, full_name="Foreign Twin")
    record = _ok(client.post(f"{DUPS}/merge", json={"keep": foreign, "merge": theirs}, headers=other["headers"]))
    assert client.post(f"{DUPS}/merges/{record['id']}/undo", headers=s["eh"]).status_code == 404


@pytest.mark.parametrize("who", ["no-role", "clients-view", "no-clients", "assigned"])
def test_others_keep_the_old_rule(client, world, who):
    s, keep, dup, _, _, _ = world
    if who == "clients-view":
        _custom(client, s, clients="view", contacts="view")
    elif who == "no-clients":
        _custom(client, s, visits="edit")
    elif who == "assigned":
        _role(client, s, "admin")
        _ok(client.put(f"/employees/{s['employee']['id']}", headers=s["headers"],
                       json={"permissions": {"assigned_client_ids": [keep, dup]}}))
    assert client.get(DUPS, headers=s["eh"]).status_code == 403
    assert client.get(f"{DUPS}/preview", params={"keep": keep, "merge": dup}, headers=s["eh"]).status_code == 403
    assert client.post(f"{DUPS}/merge", json={"keep": keep, "merge": dup}, headers=s["eh"]).status_code == 403
    assert client.get(f"{DUPS}/merges", headers=s["eh"]).status_code == 403
