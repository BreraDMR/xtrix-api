"""W57: the "campaigns" section of a role lets a staff member keep the salon's loyalty program and promo codes.

"edit" creates and changes the program, its levels, promotions and promo codes; "view" lists the promo codes.
Loyalty is money (the router asks for "money: view"), so the role needs that too.
Staff without a role and roles without the section keep the old rule - these are the owner's. Applying a code
to a visit stays open to staff as before.
"""
from datetime import date, timedelta

import pytest

from app.db.models.user import User
from tests.tenant_world import build_tenant


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def world(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070071")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070072")
    a["eh"] = headers_for(db.get(User, a["employee_user_id"]))
    return a, b


def _role(client, t, role):
    _ok(client.put(f"/employees/{t['employee']['id']}", json={"role": role}, headers=t["headers"]))


def _custom(client, t, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Loyal " + " ".join(f"{k}={v}" for k, v in sections.items()),
        "sections": {"visits": "view", **sections}}, headers=t["headers"]))
    _role(client, t, role["ref"])


def _keeps_everything(client, t, h):
    """The world's program changed, a level, promotion and promo code made and changed by `h`; status codes in order."""
    codes = [client.put("/loyalty/program", json={"cashback_percent": 7}, headers=h).status_code]
    if codes[0] != 200:
        return codes
    pid = client.get("/loyalty/program", headers=t["headers"]).json()["id"]
    level = client.post("/loyalty/levels", json={"program_id": pid, "name": "Gold", "level_number": 1,
                                                 "min_spending": 1000}, headers=h)
    codes.append(level.status_code)
    if level.status_code in (200, 201):
        codes.append(client.put(f"/loyalty/levels/{level.json()['id']}", json={"name": "Golden"}, headers=h).status_code)
        codes.append(client.delete(f"/loyalty/levels/{level.json()['id']}", headers=h).status_code)
    today = date.today()
    promo = client.post("/loyalty/promotions", json={"program_id": pid, "name": "Spring", "promotion_type": "bonus_points",
                                                     "bonus_points": 10, "start_date": today.isoformat(),
                                                     "end_date": (today + timedelta(days=30)).isoformat()}, headers=h)
    codes.append(promo.status_code)
    if promo.status_code in (200, 201):
        codes.append(client.put(f"/loyalty/promotions/{promo.json()['id']}", json={"name": "Spring+"}, headers=h).status_code)
        codes.append(client.delete(f"/loyalty/promotions/{promo.json()['id']}", headers=h).status_code)
    code = client.post("/loyalty/promo-codes", json={"code": "W57", "percent": "10"}, headers=h)
    codes.append(code.status_code)
    if code.status_code in (200, 201):
        codes.append(client.patch(f"/loyalty/promo-codes/{code.json()['id']}", json={"is_active": False},
                                  headers=h).status_code)
    return codes


def test_campaigns_edit_keeps_loyalty_and_promo_codes(client, world):
    a, b = world
    _custom(client, a, campaigns="edit", money="view")
    assert set(_keeps_everything(client, a, a["eh"])) <= {200, 201}
    listed = _ok(client.get("/loyalty/promo-codes", headers=a["eh"]))
    assert [c["code"] for c in listed] == ["W57"]
    # the owner sees what the staff member made, the other salon does not
    assert _ok(client.get("/loyalty/program", headers=a["headers"]))["cashback_percent"] == 7
    assert _ok(client.get("/loyalty/promo-codes", headers=b["headers"])) == []
    assert client.delete("/loyalty/program", headers=a["eh"]).status_code == 200
    biz = a["business"]["id"]
    assert client.post("/loyalty/program", json={"business_id": biz, "program_type": "cashback",
                                                 "cashback_percent": 5}, headers=a["eh"]).status_code in (200, 201)


def test_the_ready_admin_role_keeps_them_too(client, world):
    a, _ = world
    _role(client, a, "admin")
    assert set(_keeps_everything(client, a, a["eh"])) <= {200, 201}


def test_campaigns_view_lists_codes_but_changes_nothing(client, world):
    a, _ = world
    _ok(client.post("/loyalty/promo-codes", json={"code": "OWNER", "percent": "5"}, headers=a["headers"]))
    _custom(client, a, campaigns="view", money="view")
    assert [c["code"] for c in _ok(client.get("/loyalty/promo-codes", headers=a["eh"]))] == ["OWNER"]
    assert client.put("/loyalty/program", json={"cashback_percent": 9}, headers=a["eh"]).status_code == 403
    assert client.post("/loyalty/promo-codes", json={"code": "MINE", "percent": "5"}, headers=a["eh"]).status_code == 403


@pytest.mark.parametrize("who", ["no-role", "master", "accountant", "campaigns-without-money"])
def test_others_keep_the_old_rule(client, world, who):
    a, _ = world
    if who == "campaigns-without-money":
        _custom(client, a, campaigns="edit")
    elif who != "no-role":
        _role(client, a, who)
    assert _keeps_everything(client, a, a["eh"]) == [403]
    assert client.get("/loyalty/promo-codes", headers=a["eh"]).status_code == 403
    assert client.post("/loyalty/promo-codes", json={"code": "X1", "percent": "5"}, headers=a["eh"]).status_code == 403


def test_the_owner_still_keeps_them(client, world):
    a, _ = world
    assert set(_keeps_everything(client, a, a["headers"])) <= {200, 201}
