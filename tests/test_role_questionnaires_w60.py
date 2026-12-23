"""W60: "settings" in a role lets a staff member keep the salon's questionnaire templates.

"view" lists and opens the templates, "edit" also creates, edits, publishes them and binds them to a service.
Staff without a role (even with the old "manage services" flag) and roles without the section keep the old
rule - 403. Another salon's template stays a 404.
"""
import pytest

from app.db.models.user import User
from tests.tenant_world import build_tenant

BASE = "/businesses/me/questionnaires/"
FIELDS = [{"key": "allergies", "label": "Allergies", "type": "text", "required": False, "max_length": 200}]


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def world(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070093")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070094")
    a["eh"] = headers_for(db.get(User, a["employee_user_id"]))
    a["tpl"] = _ok(client.post(BASE, json={"name": "Alpha form", "fields": FIELDS}, headers=a["headers"]))
    b["tpl"] = _ok(client.post(BASE, json={"name": "Bravo form", "fields": FIELDS}, headers=b["headers"]))
    return a, b


def _role(client, t, role):
    _ok(client.put(f"/employees/{t['employee']['id']}", json={"role": role}, headers=t["headers"]))


def _custom(client, t, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Forms " + " ".join(f"{k}={v}" for k, v in sections.items()),
        "sections": {"visits": "view", **sections}}, headers=t["headers"]))
    _role(client, t, role["ref"])


def _writes(client, t):
    tpl = t["tpl"]["id"]
    return [
        client.post(BASE, json={"name": "Staff form", "fields": FIELDS}, headers=t["eh"]),
        client.patch(f"{BASE}{tpl}", json={"name": "Renamed"}, headers=t["eh"]),
        client.post(f"{BASE}{tpl}/publish", json={"service_id": t["service"]["id"]}, headers=t["eh"]),
    ]


def test_settings_view_lists_and_opens_the_templates(client, world):
    a, _ = world
    _custom(client, a, settings="view")
    names = [row["name"] for row in _ok(client.get(BASE, headers=a["eh"]))]
    assert names == ["Alpha form"]
    assert _ok(client.get(f"{BASE}{a['tpl']['id']}", headers=a["eh"]))["name"] == "Alpha form"
    assert all(r.status_code == 403 for r in _writes(client, a))


@pytest.mark.parametrize("role", ["custom", "admin"])
def test_settings_edit_keeps_them(client, world, role):
    a, _ = world
    if role == "custom":
        _custom(client, a, settings="edit")
    else:
        _role(client, a, "admin")
    created, renamed, published = _writes(client, a)
    assert created.status_code in (200, 201) and renamed.status_code == 200, (created.text, renamed.text)
    assert published.status_code in (200, 201), published.text
    assert published.json()["service_id"] == a["service"]["id"]
    names = sorted(row["name"] for row in _ok(client.get(BASE, headers=a["headers"])))
    assert names == ["Renamed", "Staff form"]


def test_another_salon_stays_out_of_reach(client, world):
    a, b = world
    _role(client, a, "admin")
    tpl = b["tpl"]["id"]
    assert client.get(f"{BASE}{tpl}", headers=a["eh"]).status_code == 404
    assert client.patch(f"{BASE}{tpl}", json={"name": "Taken"}, headers=a["eh"]).status_code == 404
    assert client.post(f"{BASE}{tpl}/publish", json={}, headers=a["eh"]).status_code == 404
    assert _ok(client.get(f"{BASE}{tpl}", headers=b["headers"]))["name"] == "Bravo form"


@pytest.mark.parametrize("who", ["no-role", "services-flag", "master", "accountant"])
def test_others_keep_the_old_rule(client, world, who):
    a, _ = world
    if who == "services-flag":
        _ok(client.put(f"/employees/{a['employee']['id']}", json={"permissions": {"can_manage_services": True}},
                       headers=a["headers"]))
    elif who != "no-role":
        _role(client, a, who)
    assert client.get(BASE, headers=a["eh"]).status_code == 403
    assert client.get(f"{BASE}{a['tpl']['id']}", headers=a["eh"]).status_code == 403
    assert all(r.status_code == 403 for r in _writes(client, a))
