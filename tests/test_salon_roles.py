"""I1: roles and permissions by section.

Sections: visits, clients, contacts, money, payroll, reports, export, campaigns, settings, stock; each one
none / view / edit. Ready roles live in the code; a salon makes its own. A staff member has a ready role, a
salon role or none - with none the four old flags work exactly as before. The old checks read the role:
visits edit = create visits, clients edit = edit clients, money view = see financials, settings edit =
manage services.
"""
import pytest

from app.api.core import permissions
from app.db.models.user import User

SECTIONS = ["visits", "clients", "contacts", "money", "payroll", "reports", "export", "campaigns", "settings",
            "stock"]


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business_id = _ok(client.post("/businesses/", json={"name": "Roles Salon", "business_type": "salon"},
                                  headers=h))["id"]
    body = _ok(client.post("/employees/create-with-user", json={"full_name": "Staff One",
                                                                "email": "staff.one@example.com"}, headers=h))
    employee = body.get("employee", body)
    staff = db.query(User).filter(User.email == "staff.one@example.com").one()
    return {"owner": owner, "h": h, "id": business_id, "employee": employee, "staff": staff,
            "sh": headers_for(staff)}


def _set_role(client, salon, role):
    return client.put(f"/employees/{salon['employee']['id']}", json={"role": role}, headers=salon["h"])


def test_the_ready_roles_and_sections(client, salon):
    body = _ok(client.get("/businesses/me/roles", headers=salon["h"]))
    assert body["sections"] == SECTIONS
    ready = {role["ref"]: role for role in body["roles"] if role["builtin"]}
    assert set(ready) == {"admin", "master", "accountant", "readonly"}
    assert ready["accountant"]["sections"]["payroll"] == "edit"
    assert ready["readonly"]["sections"]["visits"] == "view"
    assert set(ready["master"]["sections"]) == set(SECTIONS)
    # staff don't manage roles
    assert client.get("/businesses/me/roles", headers=salon["sh"]).status_code == 403


def test_an_owner_makes_a_salon_role(client, make_user, headers_for, salon):
    sections = {name: "none" for name in SECTIONS} | {"visits": "edit", "clients": "view"}
    made = _ok(client.post("/businesses/me/roles", json={"name": "Reception", "sections": sections,
                                                         "hide_amounts": True}, headers=salon["h"]))
    assert made["ref"] == f"custom:{made['id']}" and made["builtin"] is False
    assert made["sections"]["visits"] == "edit" and made["hide_amounts"] is True and made["hide_contacts"] is False
    # a section left out is none
    partial = _ok(client.post("/businesses/me/roles", json={"name": "Visits only", "sections": {"visits": "view"}},
                              headers=salon["h"]))
    assert partial["sections"]["money"] == "none"
    assert client.post("/businesses/me/roles", json={"name": "reception", "sections": {}},
                       headers=salon["h"]).status_code == 409
    assert client.post("/businesses/me/roles", json={"name": "Bad", "sections": {"visits": "all"}},
                       headers=salon["h"]).status_code == 422
    assert client.post("/businesses/me/roles", json={"name": "Bad", "sections": {"garden": "view"}},
                       headers=salon["h"]).status_code == 422
    renamed = _ok(client.put(f"/businesses/me/roles/{made['id']}", json={"name": "Front desk"}, headers=salon["h"]))
    assert renamed["name"] == "Front desk" and renamed["sections"]["visits"] == "edit"
    # another salon neither sees nor changes it
    other = make_user("business_owner")
    oh = headers_for(other)
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon"}, headers=oh))
    assert all(r["builtin"] for r in _ok(client.get("/businesses/me/roles", headers=oh))["roles"])
    assert client.put(f"/businesses/me/roles/{made['id']}", json={"name": "Mine"}, headers=oh).status_code == 404


def test_a_staff_member_without_a_role_keeps_the_old_flags(db, salon):
    staff = salon["staff"]
    assert permissions.can_create_visits(staff, db) is True
    assert permissions.can_view_financials(staff, db) is False
    assert salon["employee"].get("role") is None


def test_a_ready_role_decides_what_the_old_checks_allow(client, db, salon):
    employee = _ok(_set_role(client, salon, "accountant"))
    assert employee["role"] == "accountant"
    db.expire_all()
    staff = salon["staff"]
    assert permissions.can_view_financials(staff, db) is True
    assert permissions.can_create_visits(staff, db) is False
    assert permissions.can_edit_clients(staff, db) is False
    assert permissions.can_manage_services(staff, db) is False
    # the analytics endpoints behind "see financials" open up
    assert client.get("/analytics/clients/statistics", headers=salon["sh"]).status_code == 200

    _ok(_set_role(client, salon, "master"))
    db.expire_all()
    assert permissions.can_create_visits(staff, db) is True
    assert permissions.can_view_financials(staff, db) is False
    assert client.get("/analytics/clients/statistics", headers=salon["sh"]).status_code == 403

    # back to no role: the flags again
    _ok(_set_role(client, salon, None))
    db.expire_all()
    assert permissions.can_create_visits(staff, db) is True


def test_a_salon_role_is_assigned_and_only_from_this_salon(client, db, make_user, headers_for, salon):
    sections = {"money": "view", "settings": "edit"}
    role = _ok(client.post("/businesses/me/roles", json={"name": "Manager", "sections": sections},
                           headers=salon["h"]))
    assert _ok(_set_role(client, salon, role["ref"]))["role"] == role["ref"]
    db.expire_all()
    assert permissions.can_manage_services(salon["staff"], db) is True
    assert permissions.can_create_visits(salon["staff"], db) is False

    other = make_user("business_owner")
    oh = headers_for(other)
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon"}, headers=oh))
    foreign = _ok(client.post("/businesses/me/roles", json={"name": "Foreign", "sections": {}}, headers=oh))
    assert _set_role(client, salon, foreign["ref"]).status_code == 422
    assert _set_role(client, salon, "custom:999999").status_code == 422
    assert _set_role(client, salon, "boss").status_code == 422


def test_my_permissions(client, salon):
    owner = _ok(client.get("/businesses/me/roles/mine", headers=salon["h"]))
    assert owner["role"] == "owner" and set(owner["sections"].values()) == {"edit"}
    mine = _ok(client.get("/businesses/me/roles/mine", headers=salon["sh"]))
    # no role: what the old flags mean in sections
    assert mine["role"] is None
    assert mine["sections"]["visits"] == "edit" and mine["sections"]["money"] == "none"
    _ok(_set_role(client, salon, "readonly"))
    mine = _ok(client.get("/businesses/me/roles/mine", headers=salon["sh"]))
    assert mine["role"] == "readonly" and mine["sections"]["clients"] == "view"


def test_a_role_in_use_is_not_deleted(client, salon):
    role = _ok(client.post("/businesses/me/roles", json={"name": "Temp", "sections": {}}, headers=salon["h"]))
    _ok(_set_role(client, salon, role["ref"]))
    assert client.delete(f"/businesses/me/roles/{role['id']}", headers=salon["h"]).status_code == 409
    _ok(_set_role(client, salon, "master"))
    assert client.delete(f"/businesses/me/roles/{role['id']}", headers=salon["h"]).status_code == 204
    assert role["ref"] not in {r["ref"] for r in _ok(client.get("/businesses/me/roles", headers=salon["h"]))["roles"]}
