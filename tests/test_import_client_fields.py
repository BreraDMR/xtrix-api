"""The import wizard fills the salon's own client fields too (D1.3): a column per field, picked by its label."""
from app.db.models.client import Client
from app.db.models.client_field import ClientFieldValue
from tests.tenant_world import build_tenant
from tests.test_imports import _confirm, _csv, _upload

BASE = "/businesses/me/client-fields"
HEADERS = ["Name", "Phone", "Skin type", "VIP", "Visits per year", "Tools"]


def _fields(client, h):
    made = {}
    for body in ({"label": "Skin type", "kind": "select", "options": ["dry", "oily"]},
                 {"label": "VIP", "kind": "checkbox"},
                 {"label": "Visits per year", "kind": "number"},
                 {"label": "Tools", "kind": "multiselect", "options": ["file", "drill"]}):
        r = client.post(BASE, json=body, headers=h)
        assert r.status_code == 201, r.text
        made[body["label"]] = r.json()["id"]
    return made


def _preview(client, h, batch, mapping):
    assert client.put(f"/businesses/me/imports/{batch['id']}/mapping", json={"mapping": mapping},
                      headers=h).status_code == 200
    r = client.post(f"/businesses/me/imports/{batch['id']}/preview", json={"duplicate_policy": "skip"}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_field_columns_are_suggested_and_imported(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070095")
    h = a["headers"]
    ids = _fields(client, h)
    content = _csv([["Eva Field", "+420700950301", "Oily", "ano", "12", "file; drill"],
                    ["Iva Field", "+420700950302", "", "no", "", ""]], headers=HEADERS)
    batch = _upload(client, h, content).json()
    mapping = batch["suggested_mapping"]
    assert {mapping[f"field:{ids[label]}"] for label in ids} == {"Skin type", "VIP", "Visits per year", "Tools"}
    previewed = _preview(client, h, batch, mapping)
    rows = client.get(f"/businesses/me/imports/{batch['id']}/rows", headers=h).json()
    assert previewed["error_count"] == 0, rows
    assert _confirm(client, h, previewed).status_code == 200

    db.expire_all()
    eva = db.query(Client).filter(Client.full_name == "Eva Field").one()
    stored = {v.field_id: v.value for v in db.query(ClientFieldValue).filter(ClientFieldValue.client_id == eva.id)}
    assert stored == {ids["Skin type"]: "oily", ids["VIP"]: True, ids["Visits per year"]: 12,
                      ids["Tools"]: ["file", "drill"]}
    iva = db.query(Client).filter(Client.full_name == "Iva Field").one()
    stored = {v.field_id: v.value for v in db.query(ClientFieldValue).filter(ClientFieldValue.client_id == iva.id)}
    assert stored == {ids["VIP"]: False}


def test_a_value_that_does_not_fit_is_a_row_error(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070096")
    h = a["headers"]
    _fields(client, h)
    batch = _upload(client, h, _csv([["Bad Skin", "+420700960301", "wet", "", "", ""]], headers=HEADERS)).json()
    previewed = _preview(client, h, batch, batch["suggested_mapping"])
    assert previewed["error_count"] == 1
    row = client.get(f"/businesses/me/imports/{batch['id']}/rows", headers=h).json()["items"][0]
    assert row["error_code"] == "invalid_field"


def test_a_field_of_another_salon_cannot_be_mapped(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070097")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070098")
    ids = _fields(client, a["headers"])
    batch = _upload(client, b["headers"], _csv([["X", "+420700980301", "dry", "", "", ""]], headers=HEADERS)).json()
    assert not any(target.startswith("field:") for target in batch["suggested_mapping"])
    r = client.put(f"/businesses/me/imports/{batch['id']}/mapping",
                   json={"mapping": {"full_name": "Name", f"field:{ids['Skin type']}": "Skin type"}},
                   headers=b["headers"])
    assert r.status_code == 422
