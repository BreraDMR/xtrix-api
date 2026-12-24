"""Salon feature switches: one registry, one table, one check on the API side."""
from datetime import date, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.api.core import features
from app.db.models.user import User
from tests.tenant_world import build_tenant


@pytest.fixture
def ab(client, make_user, headers_for):
    return (build_tenant(client, make_user, headers_for, "Alpha", "+42060011"),
            build_tenant(client, make_user, headers_for, "Bravo", "+42060022"))


def _switch(client, headers, key, enabled):
    return client.put(f"/businesses/me/features/{key}", json={"enabled": enabled}, headers=headers)


def _states(client, headers):
    r = client.get("/businesses/me/features", headers=headers)
    assert r.status_code == 200, r.text
    return {item["key"]: item for item in r.json()}


def test_every_registered_feature_is_listed_with_its_default(client, ab):
    a, _ = ab
    states = _states(client, a["headers"])
    assert set(states) == set(features.REGISTRY)
    for key, item in states.items():
        feature = features.REGISTRY[key]
        assert item["enabled"] is feature.default
        assert item["default"] is feature.default
        assert item["requires"] == list(feature.requires)
        assert item["paid"] is feature.paid


def test_existing_salons_keep_every_feature_on(client, ab):
    # switching the registry on must not take anything away from a salon that never touched it
    a, _ = ab
    states = _states(client, a["headers"]).values()
    # group classes: off for everyone by decision 09.12, existing group services stay;
    # auto_export (D10) is new and sends the salon's data out, so it waits for the owner;
    # web_analytics (I5) is new and loads third-party trackers, so it waits too;
    # channel_chain (C4) and the questionnaire link in reminders (W69) change what clients receive
    assert {item["key"] for item in states if not item["paid"] and not item["enabled"]} == {
        "group_classes", "auto_export", "web_analytics", "channel_chain", "questionnaire_reminder"}
    # a paid feature (C10 ai_admin) is new, off until the salon buys it - nothing was taken away
    assert not any(item["enabled"] for item in states if item["paid"])
    assert client.get("/loyalty/program", headers=a["headers"]).status_code != 403
    assert client.get("/waitlist", headers=a["headers"]).status_code == 200


@pytest.mark.parametrize("key,method,path", [
    ("loyalty", "get", "/loyalty/levels"),
    ("waitlist", "get", "/waitlist"),
    ("campaigns", "get", "/businesses/me/campaigns"),
    ("questionnaires", "get", "/businesses/me/questionnaires/"),
    ("assistant", "get", "/assistant/status"),
    ("client_fields", "get", "/businesses/me/client-fields"),
    ("client_segments", "get", "/businesses/me/client-segments"),
    ("reviews", "get", "/businesses/me/reviews"),
    ("visit_series", "get", "/visits/series/999999"),
    ("resources", "get", "/businesses/me/resources"),
])
def test_a_switched_off_feature_answers_403_until_switched_back(client, ab, key, method, path):
    a, _ = ab
    before = getattr(client, method)(path, headers=a["headers"]).status_code
    assert before != 403

    r = _switch(client, a["headers"], key, False)
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False
    off = getattr(client, method)(path, headers=a["headers"])
    assert off.status_code == 403
    assert off.json()["error"]["type"] == "FeatureDisabled"

    assert _switch(client, a["headers"], key, True).status_code == 200
    assert getattr(client, method)(path, headers=a["headers"]).status_code == before


def test_the_switch_is_per_salon(client, ab):
    a, b = ab
    assert _switch(client, b["headers"], "loyalty", False).status_code == 200
    assert client.get("/loyalty/levels", headers=a["headers"]).status_code == 200
    assert _states(client, a["headers"])["loyalty"]["enabled"] is True
    assert _states(client, b["headers"])["loyalty"]["enabled"] is False


def test_staff_see_the_switches_but_cannot_flip_them(client, db, ab):
    a, _ = ab
    from app.api.core.security import create_access_token
    employee = db.get(User, a["employee_user_id"])
    staff = {"Authorization": f"Bearer {create_access_token({'sub': str(employee.id)})}"}
    assert _states(client, staff)["loyalty"]["enabled"] is True
    assert _switch(client, staff, "loyalty", False).status_code == 403
    assert _states(client, a["headers"])["loyalty"]["enabled"] is True


def test_staff_of_a_salon_with_the_feature_off_are_stopped_too(client, db, ab):
    a, _ = ab
    from app.api.core.security import create_access_token
    employee = db.get(User, a["employee_user_id"])
    staff = {"Authorization": f"Bearer {create_access_token({'sub': str(employee.id)})}"}
    assert _switch(client, a["headers"], "waitlist", False).status_code == 200
    assert client.get("/waitlist", headers=staff).status_code == 403


def test_unknown_feature_is_404(client, ab):
    a, _ = ab
    assert _switch(client, a["headers"], "teleport", False).status_code == 404


def test_owner_without_a_salon_has_nothing_to_switch(client, make_user, headers_for):
    h = headers_for(make_user("business_owner"))
    assert client.get("/businesses/me/features", headers=h).status_code == 404
    assert _switch(client, h, "loyalty", False).status_code == 404


def test_public_waitlist_join_is_closed_while_the_feature_is_off(client, ab):
    a, _ = ab
    settings = client.put("/businesses/me/public-booking", json={"is_enabled": True}, headers=a["headers"])
    assert settings.status_code == 200, settings.text
    slug = settings.json()["slug"]
    assert _switch(client, a["headers"], "waitlist", False).status_code == 200
    r = client.post(f"/public/waitlist/{slug}/join", json={
        "service_id": a["service"]["id"], "preferred_date_from": (date.today() + timedelta(days=3)).isoformat(),
        "full_name": "Wait Guest", "email": "wait.guest@example.com",
        "processing_consent": True,
    })
    assert r.status_code == 403
    assert r.json()["error"]["type"] == "FeatureDisabled"


@pytest.fixture
def chained(monkeypatch):
    registry = {
        "base": features.Feature("base", default=True),
        "addon": features.Feature("addon", default=True, requires=("base",)),
    }
    monkeypatch.setattr(features, "REGISTRY", registry)
    return registry


def test_a_feature_cannot_be_switched_on_without_what_it_needs(client, ab, chained):
    a, _ = ab
    assert _switch(client, a["headers"], "addon", False).status_code == 200
    assert _switch(client, a["headers"], "base", False).status_code == 200
    r = _switch(client, a["headers"], "addon", True)
    assert r.status_code == 409
    assert "base" in r.json()["error"]["message"]


def test_a_needed_feature_cannot_be_switched_off_under_its_dependents(client, ab, chained):
    a, _ = ab
    r = _switch(client, a["headers"], "base", False)
    assert r.status_code == 409
    assert "addon" in r.json()["error"]["message"]
    assert _states(client, a["headers"])["base"]["enabled"] is True


def test_a_feature_is_off_while_what_it_needs_is_off(db, ab, chained):
    a, _ = ab
    business_id = a["business"]["id"]
    db.execute(text("INSERT INTO business_features (business_id, key, enabled) VALUES (:b, 'base', false)"),
               {"b": business_id})
    db.commit()
    assert features.is_enabled(db, business_id, "addon") is False


def test_downgrade_refuses_while_a_salon_switched_something(db, client, ab):
    a, _ = ab
    assert _switch(client, a["headers"], "loyalty", False).status_code == 200
    config = Config("alembic.ini")
    # the test's own session still reads users; rolling back past 0100 drops a foreign key to users
    db.rollback()
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0097_contacts_client_contacts")
        with db.get_bind().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0165_subscription_price_locks"
    finally:
        db.rollback()
        command.upgrade(config, "head")


def test_group_classes_are_off_until_a_salon_turns_them_on(client, ab):
    # decision 09.12: beauty salons don't need them; the code and the data stay
    a, _ = ab
    listed = client.get("/businesses/me/features", headers=a["headers"]).json()
    assert {f["key"]: f["enabled"] for f in listed}["group_classes"] is False
    body = {"name": "Yoga", "price": 10, "duration_minutes": 60, "specialist_id": a["owner"].id, "capacity": 6}
    assert client.post("/services/", json=body, headers=a["headers"]).status_code == 403


def test_group_classes_off_keeps_new_services_to_one_seat(client, ab):
    a, _ = ab
    body = {"name": "Yoga", "price": 10, "duration_minutes": 60, "specialist_id": a["owner"].id, "capacity": 6}
    assert _switch(client, a["headers"], "group_classes", False).status_code == 200
    off = client.post("/services/", json=body, headers=a["headers"])
    assert off.status_code == 403 and off.json()["error"]["type"] == "FeatureDisabled"
    # an ordinary service, and changing a service without touching its seats, are not group classes
    ok = client.post("/services/", json={**body, "capacity": 1}, headers=a["headers"])
    assert ok.status_code in (200, 201), ok.text
    assert client.put(f"/services/{ok.json()['id']}", json={"capacity": 4}, headers=a["headers"]).status_code == 403
    assert client.put(f"/services/{ok.json()['id']}", json={"price": 12}, headers=a["headers"]).status_code == 200
    assert _switch(client, a["headers"], "group_classes", True).status_code == 200
    group = client.post("/services/", json=body, headers=a["headers"])
    assert group.status_code in (200, 201)
    # a group class made while it was on can still be edited with its seats unchanged (the form sends them)
    assert _switch(client, a["headers"], "group_classes", False).status_code == 200
    kept = client.put(f"/services/{group.json()['id']}", json={"price": 12, "capacity": 6}, headers=a["headers"])
    assert kept.status_code == 200, kept.text
    assert client.put(f"/services/{group.json()['id']}", json={"capacity": 8}, headers=a["headers"]).status_code == 403
