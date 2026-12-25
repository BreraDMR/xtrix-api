"""W59: "settings: edit" in a role lets a staff member keep the salon's booking and no-show rules.

Only those fields - the booking horizon, lead time, cancel windows, time zone and the no-show rule; the rest of
the salon (name, currency, billing, digest, ...) stays the owner's. "view", staff without a role and roles without
the section keep the old rule - 403.
"""
import pytest

from app.db.models.business import Business
from app.db.models.user import User
from tests.tenant_world import build_tenant

RULES = {"booking_horizon_days": 45, "booking_lead_time_minutes": 90, "cancel_window_hours": 12,
         "timezone": "Europe/Prague"}
NOSHOW = {"late_cancel_window_hours": 6, "noshow_rule_enabled": True, "noshow_rule_threshold": 2,
          "noshow_rule_period_months": 6, "noshow_rule_tag": "no-show", "noshow_rule_block_online": False}


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def world(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070091")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070092")
    a["eh"] = headers_for(db.get(User, a["employee_user_id"]))
    return a, b


def _role(client, t, role):
    _ok(client.put(f"/employees/{t['employee']['id']}", json={"role": role}, headers=t["headers"]))


def _custom(client, t, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Rules " + " ".join(f"{k}={v}" for k, v in sections.items()),
        "sections": {"visits": "view", **sections}}, headers=t["headers"]))
    _role(client, t, role["ref"])


def _put(client, t, body, biz=None):
    return client.put(f"/businesses/{biz or t['business']['id']}", json=body, headers=t["eh"])


def test_settings_edit_keeps_the_booking_and_noshow_rules(client, db, world):
    a, _ = world
    _custom(client, a, settings="edit")
    assert _put(client, a, RULES).status_code == 200
    assert _put(client, a, NOSHOW).status_code == 200
    db.expire_all()
    business = db.get(Business, a["business"]["id"])
    assert business.booking_horizon_days == 45 and business.cancel_window_hours == 12
    assert business.noshow_rule_enabled is True and business.noshow_rule_threshold == 2


def test_the_ready_admin_role_keeps_them_too(client, world):
    a, _ = world
    _role(client, a, "admin")
    assert _put(client, a, RULES).status_code == 200


@pytest.mark.parametrize("field,value", [("name", "Renamed"), ("currency", "EUR"), ("billing_name", "Other s.r.o."),
                                         ("morning_digest_enabled", True), ("share_clients", True)])
def test_the_rest_of_the_salon_stays_the_owners(client, db, world, field, value):
    a, _ = world
    _custom(client, a, settings="edit")
    before = getattr(db.get(Business, a["business"]["id"]), field)
    assert _put(client, a, {**RULES, field: value}).status_code == 403
    db.expire_all()
    business = db.get(Business, a["business"]["id"])
    assert getattr(business, field) == before and business.booking_horizon_days != 45


def test_another_salon_is_out_of_reach(client, world):
    a, b = world
    _role(client, a, "admin")
    assert _put(client, a, RULES, biz=b["business"]["id"]).status_code == 403


@pytest.mark.parametrize("who", ["no-role", "master", "readonly", "settings-view"])
def test_others_keep_the_old_rule(client, world, who):
    a, _ = world
    if who == "settings-view":
        _custom(client, a, settings="view")
    elif who != "no-role":
        _role(client, a, who)
    assert _put(client, a, RULES).status_code == 403
    assert _put(client, a, NOSHOW).status_code == 403


def test_the_owner_still_edits_everything(client, world):
    a, _ = world
    assert client.put(f"/businesses/{a['business']['id']}", json={**RULES, "name": "Alpha Renamed"},
                      headers=a["headers"]).status_code == 200
