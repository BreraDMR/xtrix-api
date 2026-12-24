"""W58: the "settings" section of a role lets a staff member keep the salon's gift offers.

"view" lists the offers, "edit" also creates and changes them - like the service catalogue with its prices
(`can_manage_services` is "settings: edit"). Staff without a role and roles without the section keep the old
rule - the offers are the owner's. Selling, redeeming and reversing certificates are not touched.
"""
import pytest

from app.db.models.user import User
from tests.tenant_world import build_tenant

URL = "/businesses/me/gift-offers"


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


def _offer(**overrides):
    return {"name": "Gift Money", "kind": "money", "price": 40, "face_value": 50, "validity_days": 60,
            "service_ids": [], "is_active": True, **overrides}


@pytest.fixture
def world(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070081")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070082")
    a["eh"] = headers_for(db.get(User, a["employee_user_id"]))
    a["offer"] = _ok(client.post(URL, json=_offer(name="Owner Gift"), headers=a["headers"]))
    _ok(client.post(URL, json=_offer(name="Bravo Gift"), headers=b["headers"]))
    return a, b


def _role(client, t, role):
    _ok(client.put(f"/employees/{t['employee']['id']}", json={"role": role}, headers=t["headers"]))


def _custom(client, t, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Gifts " + " ".join(f"{k}={v}" for k, v in sections.items()),
        "sections": {"visits": "view", **sections}}, headers=t["headers"]))
    _role(client, t, role["ref"])


def test_settings_edit_keeps_the_offers(client, world):
    a, _ = world
    _custom(client, a, settings="edit")
    assert [o["name"] for o in _ok(client.get(URL, headers=a["eh"]))] == ["Owner Gift"]
    made = _ok(client.post(URL, json=_offer(name="Desk Gift"), headers=a["eh"]))
    changed = _ok(client.put(f"{URL}/{a['offer']['id']}", json=_offer(name="Owner Gift", price=45), headers=a["eh"]))
    assert float(changed["price"]) == 45
    names = {o["name"] for o in _ok(client.get(URL, headers=a["headers"]))}
    assert names == {"Owner Gift", "Desk Gift"} and made["name"] == "Desk Gift"


def test_the_ready_admin_role_keeps_them_too(client, world):
    a, _ = world
    _role(client, a, "admin")
    assert client.post(URL, json=_offer(name="Admin Gift"), headers=a["eh"]).status_code == 201


def test_settings_view_lists_only(client, world):
    a, _ = world
    _custom(client, a, settings="view")
    assert [o["name"] for o in _ok(client.get(URL, headers=a["eh"]))] == ["Owner Gift"]
    assert client.post(URL, json=_offer(name="Mine"), headers=a["eh"]).status_code == 403
    assert client.put(f"{URL}/{a['offer']['id']}", json=_offer(price=1), headers=a["eh"]).status_code == 403


@pytest.mark.parametrize("who", ["no-role", "master", "accountant"])
def test_others_keep_the_old_rule(client, world, who):
    a, _ = world
    if who != "no-role":
        _role(client, a, who)
    assert client.get(URL, headers=a["eh"]).status_code == 403
    assert client.post(URL, json=_offer(name="Mine"), headers=a["eh"]).status_code == 403
    assert client.put(f"{URL}/{a['offer']['id']}", json=_offer(price=1), headers=a["eh"]).status_code == 403
