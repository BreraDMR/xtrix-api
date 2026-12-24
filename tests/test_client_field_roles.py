"""D1.4: a salon field can be limited to some roles ("visible to role X").

Empty list = everyone in the salon, as before. The owner always sees every field. A staff member sees a
limited field only when their role is on its list; staff without a role do not. A hidden field is gone
for them everywhere: the field list, the client's values, saving, the list filter and the export.
"""
import pytest

from app.db.models.user import User

BASE = "/businesses/me/client-fields"


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    _ok(client.post("/businesses/", json={"name": "Fields Salon", "business_type": "salon"}, headers=h))
    body = _ok(client.post("/employees/create-with-user", json={"full_name": "Staff Four",
                                                                "email": "staff.four@example.com"}, headers=h))
    employee = body.get("employee", body)
    staff = db.query(User).filter(User.email == "staff.four@example.com").one()
    customer = _ok(client.post("/clients/", json={"full_name": "Field Client"}, headers=h))
    open_field = _ok(client.post(BASE, json={"label": "Skin", "kind": "text"}, headers=h))
    secret = _ok(client.post(BASE, json={"label": "Diagnosis", "kind": "text", "visible_roles": ["admin"]},
                             headers=h))
    _ok(client.put(f"/clients/{customer['id']}/fields",
                   json={"values": {str(open_field["id"]): "dry", str(secret["id"]): "psoriasis"}}, headers=h))
    return {"h": h, "employee": employee, "sh": headers_for(staff), "client": customer,
            "open": open_field, "secret": secret}


def _role(client, salon, role):
    _ok(client.put(f"/employees/{salon['employee']['id']}", json={"role": role}, headers=salon["h"]))


def _sees_secret(client, salon) -> list[bool]:
    sh, cid, secret = salon["sh"], salon["client"]["id"], salon["secret"]
    return [
        any(f["id"] == secret["id"] for f in client.get(BASE, headers=sh).json()),
        any(v["field_id"] == secret["id"] for v in client.get(f"/clients/{cid}/fields", headers=sh).json()),
        "psoriasis" in client.get("/clients/export/csv", headers=sh).text,
    ]


def test_the_owner_sees_and_sets_the_roles(client, salon):
    listed = {f["id"]: f for f in client.get(BASE, headers=salon["h"]).json()}
    assert listed[salon["secret"]["id"]]["visible_roles"] == ["admin"]
    assert listed[salon["open"]["id"]]["visible_roles"] == []
    r = client.put(f"{BASE}/{salon['open']['id']}", json={"visible_roles": ["master", "admin"]}, headers=salon["h"])
    assert r.status_code == 200 and r.json()["visible_roles"] == ["master", "admin"]
    r = client.put(f"{BASE}/{salon['open']['id']}", json={"visible_roles": []}, headers=salon["h"])
    assert r.json()["visible_roles"] == []


def test_unknown_or_foreign_roles_are_refused(client, salon, make_user, headers_for):
    h = salon["h"]
    assert client.post(BASE, json={"label": "X", "kind": "text", "visible_roles": ["boss"]}, headers=h).status_code == 422
    other = headers_for(make_user("business_owner"))
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon"}, headers=other))
    foreign = _ok(client.post("/businesses/me/roles", json={"name": "Theirs", "sections": {"clients": "view"}},
                              headers=other))
    r = client.put(f"{BASE}/{salon['open']['id']}", json={"visible_roles": [foreign["ref"]]}, headers=h)
    assert r.status_code == 422
    own = _ok(client.post("/businesses/me/roles", json={"name": "Ours", "sections": {"clients": "view"}}, headers=h))
    r = client.put(f"{BASE}/{salon['open']['id']}", json={"visible_roles": [own["ref"]]}, headers=h)
    assert r.status_code == 200, r.text


def test_staff_without_the_role_do_not_see_the_field_anywhere(client, salon):
    assert _sees_secret(client, salon) == [False, False, False]
    _role(client, salon, "master")
    assert _sees_secret(client, salon) == [False, False, False]
    # the open field is still there
    sh = salon["sh"]
    assert any(f["id"] == salon["open"]["id"] for f in client.get(BASE, headers=sh).json())


def test_staff_with_the_role_see_it(client, salon):
    _role(client, salon, "admin")
    assert _sees_secret(client, salon) == [True, True, True]


def test_a_custom_role_on_the_list_sees_it(client, salon):
    role = _ok(client.post("/businesses/me/roles", json={"name": "Doctor", "sections": {
        "clients": "edit", "export": "view"}}, headers=salon["h"]))
    _ok(client.put(f"{BASE}/{salon['secret']['id']}", json={"visible_roles": [role["ref"]]}, headers=salon["h"]))
    _role(client, salon, role["ref"])
    assert _sees_secret(client, salon) == [True, True, True]


def test_staff_cannot_write_or_filter_by_a_hidden_field(client, salon):
    _role(client, salon, "master")
    sh, cid, secret = salon["sh"], salon["client"]["id"], salon["secret"]
    r = client.put(f"/clients/{cid}/fields", json={"values": {str(secret["id"]): "x"}}, headers=sh)
    assert r.status_code == 404
    r = client.get("/clients/", params={"field_id": secret["id"], "field_value": "psoriasis"}, headers=sh)
    assert r.status_code == 404
    # the owner's value is untouched
    got = {v["field_id"]: v["value"] for v in client.get(f"/clients/{cid}/fields", headers=salon["h"]).json()}
    assert got[secret["id"]] == "psoriasis"


def test_the_file_of_a_hidden_field_is_not_served(client, salon, tmp_path, monkeypatch):
    from app.api.core.config import settings
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    h, sh, cid = salon["h"], salon["sh"], salon["client"]["id"]
    scan = _ok(client.post(BASE, json={"label": "Scan", "kind": "file", "visible_roles": ["admin"]}, headers=h))
    path = f"/clients/{cid}/fields/{scan['id']}/file"
    r = client.post(path, files={"file": ("scan.pdf", b"%PDF-1.4 scan", "application/pdf")}, headers=h)
    assert r.status_code == 201, r.text
    _role(client, salon, "master")
    assert client.get(path, headers=sh).status_code == 404
    assert client.delete(path, headers=sh).status_code == 404
    assert client.post(path, files={"file": ("x.pdf", b"%PDF-1.4 x", "application/pdf")}, headers=sh).status_code == 404
    assert client.get(path, headers=h).status_code == 200
