"""I1: "hide phone and e-mail" (or contacts = none) hides the client's contacts from a staff member.

Covered: the client list, card, search, create/update answers and the client export. Staff without a role,
and roles that show contacts, see them as before.
"""
import pytest

from app.db.models.user import User

PHONE = "+420777123987"
EMAIL = "hidden.client@example.com"


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    _ok(client.post("/businesses/", json={"name": "Contacts Salon", "business_type": "salon"}, headers=h))
    body = _ok(client.post("/employees/create-with-user", json={"full_name": "Staff Three",
                                                                "email": "staff.three@example.com"}, headers=h))
    employee = body.get("employee", body)
    staff = db.query(User).filter(User.email == "staff.three@example.com").one()
    customer = _ok(client.post("/clients/", json={"full_name": "Hidden Client", "contact_phone": PHONE,
                                                  "contact_email": EMAIL}, headers=h))
    return {"h": h, "employee": employee, "sh": headers_for(staff), "client": customer}


def _role(client, salon, role):
    _ok(client.put(f"/employees/{salon['employee']['id']}", json={"role": role}, headers=salon["h"]))


def _seen(client, salon) -> list[bool]:
    sh, cid = salon["sh"], salon["client"]["id"]
    texts = [
        client.get("/clients/", headers=sh).text,
        client.get(f"/clients/{cid}", headers=sh).text,
        client.get("/clients/export/csv", headers=sh).text,
    ]
    return [PHONE in text or EMAIL in text for text in texts]


def test_staff_without_a_role_see_contacts(client, salon):
    assert _seen(client, salon) == [True, True, True]


def test_a_role_that_shows_contacts(client, salon):
    role = _ok(client.post("/businesses/me/roles", json={"name": "Desk", "sections": {
        "clients": "view", "contacts": "view", "export": "view"}}, headers=salon["h"]))
    _role(client, salon, role["ref"])
    assert _seen(client, salon) == [True, True, True]


@pytest.mark.parametrize("how", ["hide", "none"])
def test_hidden_contacts(client, salon, how):
    sections = {"clients": "edit", "export": "view", "contacts": "view" if how == "hide" else "none"}
    role = _ok(client.post("/businesses/me/roles", json={"name": f"Quiet {how}", "sections": sections,
                                                         "hide_contacts": how == "hide"}, headers=salon["h"]))
    _role(client, salon, role["ref"])
    assert _seen(client, salon) == [False, False, False]
    card = _ok(client.get(f"/clients/{salon['client']['id']}", headers=salon["sh"]))
    assert card["contact_phone"] is None and card["contact_email"] is None and card["contacts"] == []
    # their own new client: the answer doesn't echo the contacts back either
    made = _ok(client.post("/clients/", json={"full_name": "New One", "contact_phone": "+420777000555"},
                           headers=salon["sh"]))
    assert made["contact_phone"] is None
    # the owner still sees everything
    owner_card = _ok(client.get(f"/clients/{salon['client']['id']}", headers=salon["h"]))
    assert owner_card["contact_phone"] == PHONE


def _quiet(client, salon):
    role = _ok(client.post("/businesses/me/roles", json={"name": "Quiet search", "sections": {
        "clients": "edit", "export": "view", "contacts": "view"}, "hide_contacts": True}, headers=salon["h"]))
    _role(client, salon, role["ref"])


def test_hidden_contacts_cannot_be_found_by_phone_or_email(client, salon):
    """Hidden contacts are not a search key either: otherwise a known number tells whose it is."""
    _quiet(client, salon)
    sh, digits = salon["sh"], PHONE[-6:]
    for q in (digits, EMAIL, "hidden.client"):
        assert _ok(client.get("/clients/", params={"q": q}, headers=sh))["total"] == 0, q
    assert _ok(client.get("/clients/", params={"q": "Hidden"}, headers=sh))["total"] == 1   # the name still works
    assert client.get("/clients/", params={"phone": PHONE}, headers=sh).status_code == 403
    assert client.get("/clients/export/csv", params={"phone": PHONE}, headers=sh).status_code == 403
    assert client.get("/clients/search", params={"phone": PHONE}, headers=sh).status_code == 403
    assert client.get("/clients/search", params={"email": EMAIL}, headers=sh).status_code == 403
    # the owner searches as before
    assert _ok(client.get("/clients/", params={"q": digits}, headers=salon["h"]))["total"] == 1


def test_hidden_contacts_do_not_order_the_list(client, salon):
    """Sorting by a hidden column would leak its order: the list falls back to the default order."""
    _quiet(client, salon)
    _ok(client.post("/clients/", json={"full_name": "Another Client", "contact_phone": "+420777000111"},
                    headers=salon["h"]))
    by_id = [row["id"] for row in _ok(client.get("/clients/", headers=salon["sh"]))["items"]]
    for column in ("contact_phone", "contact_email"):
        for order in ("asc", "desc"):
            rows = _ok(client.get("/clients/", params={"sort_by": column, "sort_order": order},
                                  headers=salon["sh"]))["items"]
            assert [row["id"] for row in rows] == by_id, (column, order)


@pytest.mark.parametrize("how", ["hide", "none"])
def test_editing_a_card_with_hidden_contacts_keeps_them(client, salon, how):
    """W112: the web edit form sends the whole (for this role empty) contacts list back - it must not wipe them."""
    sections = {"clients": "edit", "contacts": "view" if how == "hide" else "none"}
    role = _ok(client.post("/businesses/me/roles", json={"name": f"Editor {how}", "sections": sections,
                                                         "hide_contacts": how == "hide"}, headers=salon["h"]))
    _role(client, salon, role["ref"])
    cid = salon["client"]["id"]
    for body in (
        {"full_name": "Renamed Client", "contacts": []},
        {"full_name": "Renamed Again", "contact_phone": "+420777000111", "contact_email": "other@example.com"},
        {"contacts": [{"kind": "phone", "value": "+420777000222", "is_primary": True}]},
    ):
        answer = _ok(client.put(f"/clients/{cid}", json=body, headers=salon["sh"]))
        assert answer["contacts"] == [] and answer["contact_phone"] is None
    card = _ok(client.get(f"/clients/{cid}", headers=salon["h"]))
    assert card["full_name"] == "Renamed Again"
    assert card["contact_phone"] == PHONE and card["contact_email"] == EMAIL
    assert sorted(c["value"] for c in card["contacts"]) == sorted([PHONE, EMAIL])


def test_staff_who_see_contacts_still_change_them(client, salon):
    role = _ok(client.post("/businesses/me/roles", json={"name": "Desk editor", "sections": {
        "clients": "edit", "contacts": "view"}}, headers=salon["h"]))
    _role(client, salon, role["ref"])
    cid = salon["client"]["id"]
    _ok(client.put(f"/clients/{cid}", json={"contacts": [{"kind": "phone", "value": "+420777000333", "is_primary": True}]},
                   headers=salon["sh"]))
    card = _ok(client.get(f"/clients/{cid}", headers=salon["h"]))
    assert card["contact_phone"] == "+420777000333" and card["contact_email"] is None
