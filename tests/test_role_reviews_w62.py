"""W62: "reports" in a role shows a staff member the clients' ratings of their salon's visits.

"view" and above list the ratings (and the "3 or less" filter). A role without "clients" gets them without the
client's name. Staff without a role and roles without the section keep the old rule - 403; "reports" alone does
not open the review request settings (they follow "settings" once W50 lands, the owner's before it).
"""
from datetime import timedelta

import pytest

from app.api.core import notification_tasks
from app.api.core.clock import utcnow
from app.db.models.user import User
from tests import test_review_requests as base
from tests.tenant_world import build_tenant

salon = base.salon


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def world(client, db, salon, make_user, headers_for):
    bid = salon["business"]["id"]
    base._visit(client, salon, (utcnow() - timedelta(hours=4)).replace(microsecond=0))
    notification_tasks.queue_review_requests()
    _message, token = base._token(db, base._requests(db, bid)[0])
    _ok(client.post("/public/reviews", json={"token": token, "rating": 2, "comment": "Too long a wait"}))
    staff = _ok(client.post("/employees/create-with-user", headers=salon["headers"], json={
        "full_name": "Desk Staff", "email": "desk.reviews@example.com", "phone": "+420717171719",
        "position": "staff", "base_salary": 1000}))
    salon["employee"] = staff.get("employee", staff)
    salon["eh"] = headers_for(db.query(User).filter_by(email="desk.reviews@example.com").one())
    build_tenant(client, make_user, headers_for, "Bravo", "+42070096")
    return salon


def _role(client, s, role):
    _ok(client.put(f"/employees/{s['employee']['id']}", json={"role": role}, headers=s["headers"]))


def _custom(client, s, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Desk " + " ".join(f"{k}={v}" for k, v in sections.items()), "sections": sections},
        headers=s["headers"]))
    _role(client, s, role["ref"])


@pytest.mark.parametrize("role", ["admin", "accountant", "readonly", "custom-view", "custom-edit"])
def test_reports_role_lists_the_salons_ratings(client, world, role):
    s = world
    if role.startswith("custom"):
        _custom(client, s, reports=role.split("-")[1], clients="view")
    else:
        _role(client, s, role)
    [item] = _ok(client.get("/businesses/me/reviews", headers=s["eh"]))
    assert (item["rating"], item["comment"], item["client_id"]) == (2, "Too long a wait", s["client"]["id"])
    assert item["client_name"]
    assert len(_ok(client.get("/businesses/me/reviews", params={"low": True}, headers=s["eh"]))) == 1


def test_without_clients_the_name_stays_hidden(client, world):
    s = world
    _custom(client, s, reports="view")
    [item] = _ok(client.get("/businesses/me/reviews", headers=s["eh"]))
    assert item["rating"] == 2 and item["client_name"] is None


@pytest.mark.parametrize("who", ["no-role", "master", "no-reports"])
def test_others_keep_the_old_rule(client, world, who):
    s = world
    if who == "master":
        _role(client, s, "master")
    elif who == "no-reports":
        _custom(client, s, visits="edit", clients="edit")
    assert client.get("/businesses/me/reviews", headers=s["eh"]).status_code == 403


def test_reports_do_not_open_the_review_settings(client, world):
    s = world
    _custom(client, s, reports="view", clients="view")
    assert client.get("/businesses/me/notification-settings", headers=s["eh"]).status_code == 403
    r = client.put("/businesses/me/notification-settings", headers=s["eh"], json={"review_requests_enabled": False})
    assert r.status_code == 403
