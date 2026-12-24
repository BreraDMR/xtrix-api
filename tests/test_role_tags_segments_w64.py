"""W64: "clients: edit" in a role lets a staff member keep the salon's client tags and saved segments.

Colour, rename and remove a tag; save, change and delete a segment. Renaming and removing rewrite every client of the
salon, so a staff member limited to assigned clients stays out of those two. Staff without a role, "clients: view"
and roles without the section keep the old rule - 403; another salon's segment is a 404.
"""
import pytest

from app.db.models.user import User
from tests import test_client_tags as base

TAGS = "/businesses/me/client-tags"
SEGMENTS = "/businesses/me/client-segments"


def _ok(r, codes=(200, 201, 204)):
    assert r.status_code in codes, r.text[:300]
    return r.json() if r.content else None


@pytest.fixture
def world(client, db, make_user, headers_for):
    salon = base._salon(client, make_user, headers_for, "Roletag")
    h, (a, b, _c) = salon["headers"], salon["clients"]
    client.put(f"/clients/{a}/profile", json={"tags": ["vip"]}, headers=h)
    client.put(f"/clients/{b}/profile", json={"tags": ["VIP", "morning"]}, headers=h)
    staff = _ok(client.post("/employees/create-with-user", headers=h, json={
        "full_name": "Desk Staff", "email": "desk.tags@example.com", "phone": "+420717171721",
        "position": "staff", "base_salary": 1000}))
    salon["employee"] = staff.get("employee", staff)
    salon["eh"] = headers_for(db.query(User).filter_by(email="desk.tags@example.com").one())
    salon["segment"] = _ok(client.post(SEGMENTS, json={"name": "Owners pick", "filters": {"tag": "vip"}}, headers=h))
    other = base._salon(client, make_user, headers_for, "Roletagother")
    salon["foreign"] = _ok(client.post(SEGMENTS, json={"name": "Theirs", "filters": {}}, headers=other["headers"]))
    return salon


def _role(client, s, role):
    _ok(client.put(f"/employees/{s['employee']['id']}", json={"role": role}, headers=s["headers"]))


def _custom(client, s, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Desk " + " ".join(f"{k}={v}" for k, v in sections.items()), "sections": sections},
        headers=s["headers"]))
    _role(client, s, role["ref"])


@pytest.mark.parametrize("role", ["custom", "admin", "master"])
def test_clients_edit_keeps_the_tags(client, world, role):
    s = world
    if role == "custom":
        _custom(client, s, clients="edit")
    else:
        _role(client, s, role)
    assert _ok(client.put(TAGS, json={"name": "vip", "color": "amber"}, headers=s["eh"]))["color"] == "amber"
    assert _ok(client.post(f"{TAGS}/rename", json={"name": "vip", "new_name": "Gold"}, headers=s["eh"])) == {
        "changed": 2}
    assert _ok(client.post(f"{TAGS}/remove", json={"name": "morning"}, headers=s["eh"])) == {"changed": 1}
    a, b, _ = s["clients"]
    assert base._tags(client, s["headers"], a) == ["Gold"] and base._tags(client, s["headers"], b) == ["Gold"]


@pytest.mark.parametrize("role", ["custom", "admin"])
def test_clients_edit_keeps_the_segments(client, world, role):
    s = world
    if role == "custom":
        _custom(client, s, clients="edit")
    else:
        _role(client, s, role)
    made = _ok(client.post(SEGMENTS, json={"name": "Mornings", "filters": {"tag": "morning"}}, headers=s["eh"]))
    assert made["clients"] == 1
    changed = _ok(client.put(f"{SEGMENTS}/{s['segment']['id']}", json={"name": "VIP all", "filters": {"tag": "vip"}},
                             headers=s["eh"]))
    assert changed["name"] == "VIP all"
    _ok(client.delete(f"{SEGMENTS}/{made['id']}", headers=s["eh"]))
    assert [row["name"] for row in _ok(client.get(SEGMENTS, headers=s["headers"]))] == ["VIP all"]


def test_assigned_staff_colour_and_segment_but_do_not_rewrite_the_salon(client, world):
    s = world
    a, b, _ = s["clients"]
    _role(client, s, "admin")
    _ok(client.put(f"/employees/{s['employee']['id']}", headers=s["headers"],
                   json={"permissions": {"assigned_client_ids": [a]}}))
    assert client.post(f"{TAGS}/rename", json={"name": "vip", "new_name": "x"}, headers=s["eh"]).status_code == 403
    assert client.post(f"{TAGS}/remove", json={"name": "vip"}, headers=s["eh"]).status_code == 403
    assert base._tags(client, s["headers"], b) == ["VIP", "morning"]
    _ok(client.put(TAGS, json={"name": "vip", "color": "red"}, headers=s["eh"]))
    _ok(client.post(SEGMENTS, json={"name": "Mine", "filters": {}}, headers=s["eh"]))


def test_another_salon_stays_out_of_reach(client, world):
    s = world
    _role(client, s, "admin")
    foreign = s["foreign"]["id"]
    assert client.put(f"{SEGMENTS}/{foreign}", json={"name": "Mine now", "filters": {}},
                      headers=s["eh"]).status_code == 404
    assert client.delete(f"{SEGMENTS}/{foreign}", headers=s["eh"]).status_code == 404


@pytest.mark.parametrize("who", ["no-role", "clients-view", "no-clients"])
def test_others_keep_the_old_rule(client, world, who):
    s = world
    if who == "clients-view":
        _custom(client, s, clients="view")
    elif who == "no-clients":
        _custom(client, s, visits="edit")
    assert client.put(TAGS, json={"name": "vip", "color": "red"}, headers=s["eh"]).status_code == 403
    assert client.post(f"{TAGS}/rename", json={"name": "vip", "new_name": "x"}, headers=s["eh"]).status_code == 403
    assert client.post(f"{TAGS}/remove", json={"name": "vip"}, headers=s["eh"]).status_code == 403
    assert client.post(SEGMENTS, json={"name": "Mine", "filters": {}}, headers=s["eh"]).status_code == 403
    assert client.put(f"{SEGMENTS}/{s['segment']['id']}", json={"name": "x", "filters": {}},
                      headers=s["eh"]).status_code == 403
    assert client.delete(f"{SEGMENTS}/{s['segment']['id']}", headers=s["eh"]).status_code == 403
