"""The salon's own client fields in the client list filter and in the exports (D1.3)."""
import csv
import io

from tests.tenant_world import build_tenant

BASE = "/businesses/me/client-fields"


def _world(client, make_user, headers_for, prefix):
    a = build_tenant(client, make_user, headers_for, "Alpha", prefix)
    h = a["headers"]
    skin = client.post(BASE, json={"label": "Skin type", "kind": "select", "options": ["dry", "oily"]}, headers=h).json()
    tools = client.post(BASE, json={"label": "Tools", "kind": "multiselect", "options": ["file", "drill"]},
                        headers=h).json()
    vip = client.post(BASE, json={"label": "VIP", "kind": "checkbox"}, headers=h).json()
    ids = {}
    for name, values in (
        ("Dry Drill", {skin["id"]: "dry", tools["id"]: ["drill"], vip["id"]: True}),
        ("Oily File", {skin["id"]: "oily", tools["id"]: ["file"], vip["id"]: False}),
        ("Nothing Set", {}),
    ):
        made = client.post("/clients/", json={"full_name": name}, headers=h).json()
        ids[name] = made["id"]
        if values:
            r = client.put(f"/clients/{made['id']}/fields", json={"values": {str(k): v for k, v in values.items()}},
                           headers=h)
            assert r.status_code == 200, r.text
    return a, h, ids, skin, tools, vip


def _names(client, h, **params):
    r = client.get("/clients/", params={"per_page": 100, **params}, headers=h)
    assert r.status_code == 200, r.text
    return {item["full_name"] for item in r.json()["items"]}


def test_the_list_filters_by_a_salon_field(client, make_user, headers_for):
    a, h, ids, skin, tools, vip = _world(client, make_user, headers_for, "+42070091")
    assert _names(client, h, field_id=skin["id"], field_value="dry") == {"Dry Drill"}
    assert _names(client, h, field_id=tools["id"], field_value="file") == {"Oily File"}
    assert _names(client, h, field_id=vip["id"], field_value="true") == {"Dry Drill"}
    # without a value: everyone who has the field filled
    assert _names(client, h, field_id=skin["id"]) == {"Dry Drill", "Oily File"}


def test_a_field_of_another_salon_filters_nothing_open(client, make_user, headers_for):
    a, h, ids, skin, tools, vip = _world(client, make_user, headers_for, "+42070092")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070093")
    r = client.get("/clients/", params={"field_id": skin["id"], "field_value": "dry"}, headers=b["headers"])
    assert r.status_code == 404
    assert "Dry Drill" not in r.text


def test_the_csv_export_has_a_column_per_field(client, make_user, headers_for):
    a, h, ids, skin, tools, vip = _world(client, make_user, headers_for, "+42070094")
    r = client.get("/clients/export/csv", headers=h)
    assert r.status_code == 200, r.text
    rows = {row["Full Name"]: row for row in csv.DictReader(io.StringIO(r.content.decode("utf-8-sig")))}
    assert rows["Dry Drill"]["Skin type"] == "dry"
    assert rows["Dry Drill"]["Tools"] == "drill"
    assert rows["Dry Drill"]["VIP"] == "yes" and rows["Oily File"]["VIP"] == "no"
    assert rows["Nothing Set"]["Skin type"] == ""
    filtered = client.get("/clients/export/csv", params={"field_id": skin["id"], "field_value": "oily"}, headers=h)
    names = {row["Full Name"] for row in csv.DictReader(io.StringIO(filtered.content.decode("utf-8-sig")))}
    assert names == {"Oily File"}
