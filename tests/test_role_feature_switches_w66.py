"""W66: "settings: edit" in a role lets a staff member switch the salon's features on and off.

A paid feature is still switched on only by the platform (it may be switched off). Staff without a role (the old
"services" flag included), "settings: view" and roles without the section keep the old rule - 403; the switch of
another salon stays as it is. Reading the switches stays open to everyone in the salon.
"""
import pytest

from app.db.models.user import User
from tests.tenant_world import build_tenant

FEATURES = "/businesses/me/features"


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def world(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070066")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070067")
    a["eh"] = headers_for(db.get(User, a["employee_user_id"]))
    return a, b


def _role(client, s, role):
    _ok(client.put(f"/employees/{s['employee']['id']}", json={"role": role}, headers=s["headers"]))


def _custom(client, s, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Desk " + " ".join(f"{k}={v}" for k, v in sections.items()), "sections": sections},
        headers=s["headers"]))
    _role(client, s, role["ref"])


def _states(client, headers):
    return {item["key"]: item["enabled"] for item in _ok(client.get(FEATURES, headers=headers))}


@pytest.mark.parametrize("role", ["custom", "admin"])
def test_settings_edit_switches_the_salons_features(client, world, role):
    a, b = world
    _custom(client, a, settings="edit") if role == "custom" else _role(client, a, role)
    assert _ok(client.put(f"{FEATURES}/loyalty", json={"enabled": False}, headers=a["eh"]))["enabled"] is False
    assert _states(client, a["headers"])["loyalty"] is False
    assert _states(client, b["headers"])["loyalty"] is True
    assert _ok(client.put(f"{FEATURES}/loyalty", json={"enabled": True}, headers=a["eh"]))["enabled"] is True
    assert _states(client, a["headers"])["loyalty"] is True


def test_a_paid_feature_still_waits_for_the_platform(client, world):
    a, _ = world
    _role(client, a, "admin")
    r = client.put(f"{FEATURES}/ai_admin", json={"enabled": True}, headers=a["eh"])
    assert r.status_code == 403 and r.json()["error"]["detail"]["code"] == "feature_paid", r.text[:300]
    assert _states(client, a["headers"])["ai_admin"] is False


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
    assert _states(client, a["eh"])["loyalty"] is True
    assert client.put(f"{FEATURES}/loyalty", json={"enabled": False}, headers=a["eh"]).status_code == 403
    assert _states(client, a["headers"])["loyalty"] is True
