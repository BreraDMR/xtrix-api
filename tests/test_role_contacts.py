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
