"""W65: "settings: edit" in a role lets a staff member keep the salon's client fields and resources.

Add, change and remove a client field or a resource (rooms, equipment and the services they serve). Reading the
lists and filling the values stay as they were. Staff without a role (the old "services" flag included),
"settings: view" and roles without the section keep the old rule - 403; another salon's field or resource - 404.
"""
import pytest

from app.db.models.user import User
from tests.tenant_world import build_tenant

FIELDS = "/businesses/me/client-fields"
RESOURCES = "/businesses/me/resources"


def _ok(r, codes=(200, 201, 204)):
    assert r.status_code in codes, r.text[:300]
    return r.json() if r.content else None


@pytest.fixture
def world(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070097")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070098")
    a["eh"] = headers_for(db.get(User, a["employee_user_id"]))
    return a, b


def _role(client, s, role):
    _ok(client.put(f"/employees/{s['employee']['id']}", json={"role": role}, headers=s["headers"]))


def _custom(client, s, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Desk " + " ".join(f"{k}={v}" for k, v in sections.items()), "sections": sections},
        headers=s["headers"]))
    _role(client, s, role["ref"])


@pytest.mark.parametrize("role", ["custom", "admin"])
def test_settings_edit_keeps_the_client_fields(client, world, role):
    a, _ = world
    _custom(client, a, settings="edit") if role == "custom" else _role(client, a, role)
    made = _ok(client.post(FIELDS, json={"label": "Hair type", "kind": "select", "options": ["fine", "thick"]},
                           headers=a["eh"]))
    changed = _ok(client.put(f"{FIELDS}/{made['id']}", json={"label": "Hair"}, headers=a["eh"]))
    assert changed["label"] == "Hair"
    _ok(client.delete(f"{FIELDS}/{a['client_field']['id']}", headers=a["eh"]))
    labels = [row["label"] for row in _ok(client.get(FIELDS, headers=a["headers"]))]
    assert labels == ["Hair"]


@pytest.mark.parametrize("role", ["custom", "admin"])
def test_settings_edit_keeps_the_resources(client, world, role):
    a, _ = world
    _custom(client, a, settings="edit") if role == "custom" else _role(client, a, role)
    made = _ok(client.post(RESOURCES, json={"name": "Laser", "quantity": 1, "service_ids": [a["service"]["id"]]},
                           headers=a["eh"]))
    assert made["service_ids"] == [a["service"]["id"]]
    changed = _ok(client.put(f"{RESOURCES}/{made['id']}", json={"name": "Laser 2", "quantity": 2, "service_ids": []},
                             headers=a["eh"]))
    assert changed["quantity"] == 2
    _ok(client.delete(f"{RESOURCES}/{a['resource']['id']}", headers=a["eh"]))
    assert [row["name"] for row in _ok(client.get(RESOURCES, headers=a["headers"]))] == ["Laser 2"]


def test_another_salon_stays_out_of_reach(client, world):
    a, b = world
    _role(client, a, "admin")
    assert client.put(f"{FIELDS}/{b['client_field']['id']}", json={"label": "Mine"}, headers=a["eh"]).status_code == 404
    assert client.delete(f"{FIELDS}/{b['client_field']['id']}", headers=a["eh"]).status_code == 404
    assert client.put(f"{RESOURCES}/{b['resource']['id']}", json={"name": "Mine", "quantity": 1, "service_ids": []},
                      headers=a["eh"]).status_code == 404
    assert client.delete(f"{RESOURCES}/{b['resource']['id']}", headers=a["eh"]).status_code == 404
    # nor a service of the other salon linked to a resource here
    assert client.post(RESOURCES, json={"name": "X", "quantity": 1, "service_ids": [b["service"]["id"]]},
                       headers=a["eh"]).status_code in (404, 422)


@pytest.mark.parametrize("who", ["no-role", "old-services-flag", "settings-view", "no-settings"])
def test_others_keep_the_old_rule(client, world, who):
    a, _ = world
    if who == "old-services-flag":
        _ok(client.put(f"/employees/{a['employee']['id']}", headers=a["headers"],
                       json={"permissions": {"can_manage_services": True}}))
    elif who == "settings-view":
        _custom(client, a, settings="view")
    elif who == "no-settings":
        _custom(client, a, clients="edit", visits="edit")
    assert client.get(FIELDS, headers=a["eh"]).status_code == 200
    assert client.get(RESOURCES, headers=a["eh"]).status_code == 200
    assert client.post(FIELDS, json={"label": "Mine", "kind": "text"}, headers=a["eh"]).status_code == 403
    assert client.put(f"{FIELDS}/{a['client_field']['id']}", json={"label": "x"}, headers=a["eh"]).status_code == 403
    assert client.delete(f"{FIELDS}/{a['client_field']['id']}", headers=a["eh"]).status_code == 403
    assert client.post(RESOURCES, json={"name": "Mine", "quantity": 1, "service_ids": []},
                       headers=a["eh"]).status_code == 403
    assert client.delete(f"{RESOURCES}/{a['resource']['id']}", headers=a["eh"]).status_code == 403
