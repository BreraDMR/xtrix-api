"""The salon's own client fields (D1.1): the owner describes them, staff fill them in the client card.

Types: text, number, select, multiselect, date, datetime, checkbox. A field belongs to one salon;
its values live per salon and client, so another salon never sees them.
"""
from tests.tenant_world import build_tenant

BASE = "/businesses/me/client-fields"


def _field(client, headers, **body):
    r = client.post(BASE, json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_the_owner_describes_fields_and_staff_fill_them(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070081")
    h = a["headers"]
    allergy = _field(client, h, label="Allergy", kind="text", required=True)
    skin = _field(client, h, label="Skin type", kind="select", options=["dry", "oily"])
    tools = _field(client, h, label="Preferred tools", kind="multiselect", options=["file", "drill", "scissors"])
    visits = _field(client, h, label="Visits per year", kind="number")
    consent = _field(client, h, label="Photo consent", kind="checkbox")
    since = _field(client, h, label="Client since", kind="date")
    patch = _field(client, h, label="Patch test", kind="datetime")
    assert allergy["kind"] == "text" and allergy["required"] is True and allergy["in_card"] is True
    listed = client.get(BASE, headers=h).json()
    assert [f["label"] for f in listed][-7:] == ["Allergy", "Skin type", "Preferred tools", "Visits per year",
                                                  "Photo consent", "Client since", "Patch test"]

    cid = a["client"]["id"]
    values = {
        str(allergy["id"]): "Latex", str(skin["id"]): "dry", str(tools["id"]): ["file", "drill"],
        str(visits["id"]): 12, str(consent["id"]): True, str(since["id"]): "2024-05-01",
        str(patch["id"]): "2026-12-01T10:30:00",
    }
    r = client.put(f"/clients/{cid}/fields", json={"values": values}, headers=h)
    assert r.status_code == 200, r.text
    got = {str(v["field_id"]): v["value"] for v in client.get(f"/clients/{cid}/fields", headers=h).json()}
    assert got[str(allergy["id"])] == "Latex" and got[str(tools["id"])] == ["file", "drill"]
    assert got[str(visits["id"])] == 12 and got[str(consent["id"])] is True



def test_values_are_checked_by_type(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070082")
    h, cid = a["headers"], a["client"]["id"]
    skin = _field(client, h, label="Skin type", kind="select", options=["dry", "oily"])
    num = _field(client, h, label="Count", kind="number")
    day = _field(client, h, label="Day", kind="date")
    flag = _field(client, h, label="Flag", kind="checkbox")
    for field, bad in ((skin, "wet"), (num, "many"), (day, "31.02.2024"), (flag, "yes")):
        r = client.put(f"/clients/{cid}/fields", json={"values": {str(field["id"]): bad}}, headers=h)
        assert r.status_code == 422, (field["kind"], r.text)


def test_a_required_field_cannot_be_cleared_and_empty_clears_others(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070083")
    h, cid = a["headers"], a["client"]["id"]
    req = _field(client, h, label="Allergy", kind="text", required=True)
    opt = _field(client, h, label="Note", kind="text")
    assert client.put(f"/clients/{cid}/fields", json={"values": {str(req["id"]): "None", str(opt["id"]): "x"}},
                      headers=h).status_code == 200
    assert client.put(f"/clients/{cid}/fields", json={"values": {str(req["id"]): ""}},
                      headers=h).status_code == 422
    assert client.put(f"/clients/{cid}/fields", json={"values": {str(opt["id"]): None}},
                      headers=h).status_code == 200
    got = {v["field_id"] for v in client.get(f"/clients/{cid}/fields", headers=h).json()}
    assert got & {req["id"], opt["id"]} == {req["id"]}


def test_field_settings_are_the_owners_and_labels_are_unique(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070084")
    h = a["headers"]
    field = _field(client, h, label="Allergy", kind="text")
    assert client.post(BASE, json={"label": " allergy ", "kind": "text"}, headers=h).status_code == 409
    assert client.post(BASE, json={"label": "List", "kind": "select", "options": []}, headers=h).status_code == 422
    assert client.post(BASE, json={"label": "Bad", "kind": "signature"}, headers=h).status_code == 422
    r = client.put(f"{BASE}/{field['id']}", json={"label": "Allergies", "required": True}, headers=h)
    assert r.status_code == 200 and r.json()["label"] == "Allergies" and r.json()["kind"] == "text"
    # archived: gone from the list, its values stay in the database
    assert client.delete(f"{BASE}/{field['id']}", headers=h).status_code == 204
    assert field["id"] not in {f["id"] for f in client.get(BASE, headers=h).json()}


def test_another_salon_sees_nothing(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070085")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070086")
    field = _field(client, a["headers"], label="Alpha secret", kind="text")
    cid = a["client"]["id"]
    client.put(f"/clients/{cid}/fields", json={"values": {str(field["id"]): "Alpha value"}}, headers=a["headers"])

    assert "Alpha" not in client.get(BASE, headers=b["headers"]).text
    assert client.put(f"{BASE}/{field['id']}", json={"label": "x"}, headers=b["headers"]).status_code == 404
    assert client.delete(f"{BASE}/{field['id']}", headers=b["headers"]).status_code == 404
    assert client.get(f"/clients/{cid}/fields", headers=b["headers"]).status_code in (403, 404)
    # B's own client cannot take A's field either
    r = client.put(f"/clients/{b['client']['id']}/fields", json={"values": {str(field["id"]): "x"}},
                   headers=b["headers"])
    assert r.status_code in (404, 422)


def test_staff_read_the_fields_but_do_not_configure_them(client, db, make_user, headers_for):
    from app.db.models.user import User

    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070087")
    staff = headers_for(db.get(User, a["employee_user_id"]))
    assert client.get(BASE, headers=staff).status_code == 200
    assert client.post(BASE, json={"label": "Mine", "kind": "text"}, headers=staff).status_code == 403
    assert client.delete(f"{BASE}/{a['client_field']['id']}", headers=staff).status_code == 403
