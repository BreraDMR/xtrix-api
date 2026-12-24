"""W94: a salon's own client field of type "file" (PLAN 3.4).

The owner adds a field of kind `file`; staff who may edit clients upload a JPEG, PNG, WebP or PDF up to 10 MB into
the client card (the files folder, B3, like questionnaire attachments), download it and remove it. The value is
JSON in client_field_values - no migration. The booking form never asks for a file; the list filter "filled in"
and the CSV export (the file name) work; the client's data export carries the file, and forgetting the client
or the salon removes it from the disk.
"""
import csv
import io
import zipfile
from datetime import timedelta

import pytest

from app.api.core import salon_exit
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.user import User
from tests.tenant_world import build_tenant

BASE = "/businesses/me/client-fields"
PDF = b"%PDF-1.4 consent signed"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest.fixture
def files_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    return tmp_path


def _field(client, h, **body):
    r = client.post(BASE, json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, h, cid, fid, content=PDF, name="consent.pdf", content_type="application/pdf"):
    return client.post(f"/clients/{cid}/fields/{fid}/file", files={"file": (name, content, content_type)}, headers=h)


def _stored(files_dir):
    return [p for p in files_dir.rglob("*") if p.is_file()]


def test_the_owner_adds_a_file_field_and_staff_upload_download_and_remove(client, make_user, headers_for, files_dir):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070071")
    h, cid = a["headers"], a["client"]["id"]
    consent = _field(client, h, label="Signed consent", kind="file")
    assert consent["kind"] == "file" and consent["options"] is None

    r = _upload(client, h, cid, consent["id"])
    assert r.status_code == 201, r.text
    value = r.json()["value"]
    assert value["filename"] == "consent.pdf" and value["content_type"] == "application/pdf"
    assert value["size_bytes"] == len(PDF)
    assert value["url"] == f"/clients/{cid}/fields/{consent['id']}/file"
    assert "key" not in value and "storage_key" not in value
    got = {v["field_id"]: v["value"] for v in client.get(f"/clients/{cid}/fields", headers=h).json()}
    assert got[consent["id"]]["filename"] == "consent.pdf"

    file = client.get(f"/clients/{cid}/fields/{consent['id']}/file", headers=h)
    assert file.status_code == 200 and file.content == PDF
    assert file.headers["content-type"] == "application/pdf"
    assert file.headers["cache-control"] == "private, no-store"

    # a new upload replaces the old file on the disk too
    assert _upload(client, h, cid, consent["id"], PNG, "scan.png", "image/png").status_code == 201
    assert len(_stored(files_dir)) == 1
    assert client.get(f"/clients/{cid}/fields/{consent['id']}/file", headers=h).content == PNG

    # saving the card with the value as it came back keeps the file
    r = client.put(f"/clients/{cid}/fields", json={"values": {str(consent["id"]): got[consent["id"]]}}, headers=h)
    assert r.status_code == 200, r.text
    assert len(_stored(files_dir)) == 1

    assert client.delete(f"/clients/{cid}/fields/{consent['id']}/file", headers=h).status_code == 204
    assert _stored(files_dir) == []
    assert consent["id"] not in {v["field_id"] for v in client.get(f"/clients/{cid}/fields", headers=h).json()}
    assert client.get(f"/clients/{cid}/fields/{consent['id']}/file", headers=h).status_code == 404


def test_clearing_the_value_in_the_card_removes_the_file(client, make_user, headers_for, files_dir):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070072")
    h, cid = a["headers"], a["client"]["id"]
    consent = _field(client, h, label="Signed consent", kind="file")
    assert _upload(client, h, cid, consent["id"]).status_code == 201
    r = client.put(f"/clients/{cid}/fields", json={"values": {str(consent["id"]): None}}, headers=h)
    assert r.status_code == 200, r.text
    assert _stored(files_dir) == []


def test_a_file_value_comes_only_through_the_upload(client, make_user, headers_for, files_dir):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070073")
    h, cid = a["headers"], a["client"]["id"]
    consent = _field(client, h, label="Signed consent", kind="file")
    for bad in ("consent.pdf", {"filename": "consent.pdf", "url": "/elsewhere"}, {"key": "../../etc/passwd"}):
        r = client.put(f"/clients/{cid}/fields", json={"values": {str(consent["id"]): bad}}, headers=h)
        assert r.status_code == 422, (bad, r.text)


def test_the_type_and_size_are_checked(client, make_user, headers_for, files_dir, monkeypatch):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070074")
    h, cid = a["headers"], a["client"]["id"]
    consent = _field(client, h, label="Signed consent", kind="file")
    note = _field(client, h, label="Note", kind="text")
    assert _upload(client, h, cid, consent["id"], b"MZ\x90\x00 exe", "virus.exe", "application/octet-stream") \
        .status_code == 422
    # the bytes must be what the type says
    assert _upload(client, h, cid, consent["id"], b"<html>", "fake.pdf", "application/pdf").status_code == 422
    from app.api.core import questionnaire_attachments
    monkeypatch.setattr(questionnaire_attachments, "MAX_ATTACHMENT_BYTES", 10)
    assert _upload(client, h, cid, consent["id"]).status_code == 413
    # only a file field takes a file
    assert _upload(client, h, cid, note["id"]).status_code == 422
    assert _stored(files_dir) == []


def test_a_required_file_cannot_be_removed(client, make_user, headers_for, files_dir):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070075")
    h, cid = a["headers"], a["client"]["id"]
    consent = _field(client, h, label="Signed consent", kind="file", required=True)
    assert _upload(client, h, cid, consent["id"]).status_code == 201
    assert client.delete(f"/clients/{cid}/fields/{consent['id']}/file", headers=h).status_code == 422
    r = client.put(f"/clients/{cid}/fields", json={"values": {str(consent["id"]): None}}, headers=h)
    assert r.status_code == 422
    assert len(_stored(files_dir)) == 1


def test_rights_follow_the_field_values(client, db, make_user, headers_for, files_dir):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070076")
    b = build_tenant(client, make_user, headers_for, "Beta", "+42070077")
    h, cid = a["headers"], a["client"]["id"]
    consent = _field(client, h, label="Signed consent", kind="file")
    assert _upload(client, h, cid, consent["id"]).status_code == 201
    url = f"/clients/{cid}/fields/{consent['id']}/file"
    # another salon neither reads nor writes
    assert client.get(url, headers=b["headers"]).status_code in (403, 404)
    assert _upload(client, b["headers"], cid, consent["id"]).status_code in (403, 404)
    assert client.delete(url, headers=b["headers"]).status_code in (403, 404)
    # nor through its own client with our field
    other = b["client"]["id"]
    assert _upload(client, b["headers"], other, consent["id"]).status_code == 404
    assert len(_stored(files_dir)) == 1


def test_the_booking_form_never_asks_for_a_file(client, make_user, headers_for, files_dir):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070078")
    h = a["headers"]
    r = client.post(BASE, json={"label": "Signed consent", "kind": "file", "in_booking": True}, headers=h)
    assert r.status_code == 422, r.text
    consent = _field(client, h, label="Signed consent", kind="file")
    r = client.put(f"{BASE}/{consent['id']}", json={"in_booking": True}, headers=h)
    assert r.status_code == 422, r.text


def test_the_list_filter_and_the_export_know_the_file(client, make_user, headers_for, files_dir):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070079")
    h, cid = a["headers"], a["client"]["id"]
    consent = _field(client, h, label="Signed consent", kind="file")
    assert _upload(client, h, cid, consent["id"]).status_code == 201
    other = client.post("/clients/", json={"full_name": "No Consent"}, headers=h).json()["id"]
    listed = client.get("/clients/", params={"per_page": 100, "field_id": consent["id"]}, headers=h).json()
    ids = {item["id"] for item in listed["items"]}
    assert cid in ids and other not in ids
    by_name = client.get("/clients/", params={"per_page": 100, "field_id": consent["id"], "field_value": "consent"},
                         headers=h).json()
    assert {item["id"] for item in by_name["items"]} == {cid}
    r = client.get("/clients/export/csv", headers=h)
    rows = {row["Full Name"]: row for row in csv.DictReader(io.StringIO(r.content.decode("utf-8-sig")))}
    assert rows[a["client"]["full_name"]]["Signed consent"] == "consent.pdf"
    assert rows["No Consent"]["Signed consent"] == ""


def test_the_import_does_not_offer_a_file_field(client, db, make_user, headers_for, files_dir):
    from app.api.core.import_service import active_client_fields
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070080")
    h = a["headers"]
    consent = _field(client, h, label="Signed consent", kind="file")
    note = _field(client, h, label="Note", kind="text")
    fields = active_client_fields(db, a["business"]["id"])
    assert note["id"] in fields and consent["id"] not in fields


def test_the_clients_data_export_carries_the_file_and_erasure_removes_it(client, make_user, headers_for, files_dir):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070081")
    h, cid = a["headers"], a["client"]["id"]
    consent = _field(client, h, label="Signed consent", kind="file")
    assert _upload(client, h, cid, consent["id"]).status_code == 201
    archive = zipfile.ZipFile(io.BytesIO(client.get(f"/clients/{cid}/personal-data", headers=h).content))
    entries = [name for name in archive.namelist() if name.startswith("files/client_fields/")]
    assert len(entries) == 1 and entries[0].endswith("consent.pdf")
    assert archive.read(entries[0]) == PDF
    salon = zipfile.ZipFile(io.BytesIO(client.get("/businesses/me/export", headers=h).content))
    assert any(name.startswith("files/client_fields/") for name in salon.namelist())

    r = client.post(f"/clients/{cid}/erase", json={"confirm_name": a["client"]["full_name"]}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["files_removed"] == 1
    assert _stored(files_dir) == []


def test_wiping_a_salon_removes_its_field_files(client, db, make_user, headers_for, files_dir):
    a = build_tenant(client, make_user, headers_for, "Wfa", "+42070082")
    b = build_tenant(client, make_user, headers_for, "Wfb", "+42070083")
    for tenant in (a, b):
        field = _field(client, tenant["headers"], label="Signed consent", kind="file")
        tenant["file_field"] = field["id"]
        assert _upload(client, tenant["headers"], tenant["client"]["id"], field["id"]).status_code == 201
    assert len(_stored(files_dir)) == 2
    assert client.post("/businesses/me/deletion", json={"confirm_name": "Wfa Salon"},
                       headers=a["headers"]).status_code == 200
    # the schedule only archives (W23); the files go when the owner asks for it in writing
    assert salon_exit.run(db, utcnow() + timedelta(days=91)) == 1
    assert len(_stored(files_dir)) == 2
    salon_exit.erase_now(db, a["business"]["id"], "Wfa Salon")
    left = _stored(files_dir)
    assert len(left) == 1 and f"/{b['business']['id']}/" in str(left[0])
    # the other salon still downloads its own
    url = f"/clients/{b['client']['id']}/fields/{b['file_field']}/file"
    assert client.get(url, headers=b["headers"]).content == PDF


def test_staff_without_client_rights_read_but_do_not_change(client, db, make_user, headers_for, files_dir):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070084")
    h, cid = a["headers"], a["client"]["id"]
    consent = _field(client, h, label="Signed consent", kind="file")
    assert _upload(client, h, cid, consent["id"]).status_code == 201
    staff = headers_for(db.get(User, a["employee_user_id"]))
    values_status = client.get(f"/clients/{cid}/fields", headers=staff).status_code
    file_status = client.get(f"/clients/{cid}/fields/{consent['id']}/file", headers=staff).status_code
    # downloading follows reading the values
    assert file_status == (200 if values_status == 200 else file_status) and file_status in (200, 403, 404)
    can_put = client.put(f"/clients/{cid}/fields", json={"values": {}}, headers=staff).status_code == 200
    up = _upload(client, staff, cid, consent["id"]).status_code
    assert (up == 201) == can_put
