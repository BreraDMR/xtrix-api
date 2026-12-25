"""Every staff route as a member whose role opens nothing, and the writes a "view" role must not make (I1, W50-W66).

The routes a role opens are checked one by one next to each of them. This walk is the other way round: whatever is
not on the short list below has to be closed, so a route that forgets its gate shows up here.
"""
import pytest

from app.api.core.roles import SECTIONS
from app.db.models.user import User
from app.main import app
from tests import test_tenant_isolation as isolation
from tests.test_tenant_isolation import OPERATIONS, _call, _ids

world = isolation.world

# not the salon's staff screens: guests, visitors, the service itself
OUTSIDE = ("/public/", "/auth/", "/visitor/", "/app/", "/integrations/", "/metrics/", "/telegram/", "/users/",
           "/user-preferences/", "/onboarding/", "/offers", "/specialist-profiles/")

# what anyone on the staff may do whatever the role says
OPEN_TO_STAFF = {
    "GET /",
    # the salon they work in, what is switched on there and its dictionaries (labels, no people and no money)
    "GET /businesses/", "GET /businesses/me", "GET /businesses/mine", "GET /businesses/{business_id}",
    "GET /businesses/me/features", "GET /businesses/me/roles/mine", "GET /channels/providers",
    "GET /businesses/me/client-fields", "GET /businesses/me/client-segments",
    "GET /businesses/me/client-segments/builtin", "GET /businesses/me/client-tags", "GET /businesses/me/resources",
    # one service: they quote it to the client (the whole price list is a management view)
    "GET /services/{service_id}", "GET /services/{service_id}/materials",
    # their own things: pay, leave, tasks, the assistant's chats
    "GET /employees/me/salary/current", "GET /employees/me/salary/history",
    "GET /leave-requests/", "POST /leave-requests/", "GET /tasks/",
    "GET /assistant/conversations", "GET /assistant/status",
    # whether the "write to us" form is on (XT-1208), nothing about the salon
    "GET /support/config",
    # the subscription tells the app what to show; a staff member has none of their own
    "GET /subscriptions/access", "GET /subscriptions/history", "GET /subscriptions/invoices", "GET /subscriptions/me",
    "GET /subscriptions/plans", "GET /subscriptions/trial/status", "GET /subscriptions/usage",
}


@pytest.fixture
def staff(world, client, db, headers_for):
    """Makes a staff member of salon A with every section of the role at one level (None: no role)."""
    a, _b = world

    def make(level):
        name = f"Sweep {level}"
        email = f"sweep.{level}@example.com".lower()
        made = client.post("/employees/create-with-user", json={"full_name": name, "email": email}, headers=a["headers"])
        assert made.status_code in (200, 201), made.text
        employee = made.json().get("employee", made.json())
        if level:
            role = client.post("/businesses/me/roles", headers=a["headers"],
                               json={"name": name, "sections": {section: level for section in SECTIONS}})
            assert role.status_code in (200, 201), role.text
            r = client.put(f"/employees/{employee['id']}", json={"role": role.json()["ref"]}, headers=a["headers"])
            assert r.status_code == 200, r.text
        return headers_for(db.query(User).filter(User.email == email).one())
    return make


def test_a_role_that_opens_nothing_opens_nothing(world, staff):
    from fastapi.testclient import TestClient
    client = TestClient(app, raise_server_exceptions=False)
    a, _b = world
    ids, headers = _ids(a), staff("none")
    opened, crashed, refused = [], [], 0
    # deletes last, so an object that is gone doesn't answer 404 for a missing gate
    order = {"GET": 0, "POST": 1, "PUT": 2, "PATCH": 2, "DELETE": 3}
    for method, path in sorted(OPERATIONS, key=lambda op: order[op[0]]):
        if path.startswith(OUTSIDE):
            continue
        status = _call(client, method, path, ids, headers).status_code
        refused += status == 403
        if status == 500:
            crashed.append(f"{method} {path}")
        elif status < 300 and f"{method} {path}" not in OPEN_TO_STAFF:
            opened.append(f"{method} {path}: {status}")
    assert refused > 150, refused
    assert not crashed, crashed
    assert not opened, "\n".join(opened)


def test_view_only_changes_neither_visits_nor_services(world, client, staff):
    a, _b = world
    h, visit, service = staff("view"), a["visit"]["id"], a["service"]["id"]
    assert client.get(f"/visits/{visit}", headers=h).status_code == 200
    codes = {
        "edit visit": client.put(f"/visits/{visit}", json={"note": "changed"}, headers=h),
        "delete visit": client.delete(f"/visits/{visit}", headers=h),
        "restore visit": client.post(f"/visits/{visit}/restore", headers=h),
        "cancel series": client.post(f"/visits/series/{a['visit_series']['series_id']}/cancel", json={}, headers=h),
        "send reminders": client.post("/visits/reminders/send", headers=h),
        "edit service": client.put(f"/services/{service}", json={"price": 1}, headers=h),
        "materials": client.put(f"/services/{service}/materials", json={"materials": []}, headers=h),
        "restore service": client.post(f"/services/{service}/restore", headers=h),
        "delete service": client.delete(f"/services/{service}", headers=h),
        "referrer": client.put(f"/loyalty/referrals/{a['client']['id']}", json={"referred_by_client_id": None}, headers=h),
    }
    assert {what: r.status_code for what, r in codes.items()} == {what: 403 for what in codes}
    assert client.get(f"/visits/{visit}", headers=a["headers"]).json()["note"] == a["visit"]["note"]


def test_staff_without_the_services_right_cannot_change_the_price_list(world, client, staff):
    """No role: the old "can manage services" checkbox decides, and it is off by default."""
    a, _b = world
    h, service = staff(None), a["service"]["id"]
    assert client.put(f"/services/{service}", json={"price": 1}, headers=h).status_code == 403
    assert client.delete(f"/services/{service}", headers=h).status_code == 403
    assert client.get(f"/services/{service}", headers=a["headers"]).json()["price"] == a["service"]["price"]


def test_the_assistant_keeps_to_the_role_too(world, db, staff):
    """It calls the route functions directly, so a gate on the route alone would not hold it."""
    from zoneinfo import ZoneInfo

    from fastapi import HTTPException

    from app.ai import client_search
    from app.ai.executor import _Run
    from app.api.core.clock import utcnow
    from app.schemas.visit import VisitUpdate
    a, _b = world
    staff("view"), staff("none")
    viewer, closed = (db.query(User).filter(User.email == f"sweep.{level}@example.com").one() for level in ("view", "none"))
    run = _Run(db, viewer, "en", ZoneInfo("Europe/Prague"), utcnow())
    with pytest.raises(HTTPException) as refused:
        run.update_visit(a["visit"]["id"], VisitUpdate(status="cancelled"))
    assert refused.value.status_code == 403
    assert client_search.own_clients(db, viewer) and not client_search.own_clients(db, closed)


def test_hidden_contacts_stay_hidden_on_every_route(world, client, db, headers_for):
    """Every section open, contacts hidden: no read, export or save answers with the client's phone or e-mail."""
    from fastapi.testclient import TestClient

    quiet = TestClient(app, raise_server_exceptions=False)
    a, _b = world
    phone, email = a["client"]["contact_phone"], a["client"]["contact_email"]
    assert phone and email
    made = client.post("/employees/create-with-user", json={"full_name": "No Contacts", "email": "no.contacts@example.com"},
                       headers=a["headers"])
    employee = made.json().get("employee", made.json())
    role = client.post("/businesses/me/roles", headers=a["headers"], json={
        "name": "No contacts", "sections": {section: "edit" for section in SECTIONS}, "hide_contacts": True})
    assert role.status_code in (200, 201), role.text
    assert client.put(f"/employees/{employee['id']}", json={"role": role.json()["ref"]}, headers=a["headers"]).status_code == 200
    headers = headers_for(db.query(User).filter(User.email == "no.contacts@example.com").one())
    ids = _ids(a)
    digits = phone.lstrip("+")
    seen, owner_saw = [], 0
    for method, path in sorted(OPERATIONS, key=lambda op: ({"GET": 0, "POST": 1, "PUT": 2, "PATCH": 2, "DELETE": 3}[op[0]], op[1])):
        if path.startswith(OUTSIDE):
            continue
        if method == "GET":
            own = isolation._text(_call(quiet, method, path, ids, a["headers"]))
            owner_saw += digits in own or email in own
        r = _call(quiet, method, path, ids, headers)
        text = isolation._text(r) if r.status_code < 500 else ""
        if digits in text or email in text:
            seen.append(f"{method} {path}: {r.status_code}")
    assert owner_saw >= 4, owner_saw
    assert not seen, "\n".join(seen)
    card = client.get(f"/clients/{a['client']['id']}", headers=a["headers"])
    if card.status_code == 200:
        assert (card.json()["contact_phone"], card.json()["contact_email"]) == (phone, email)
