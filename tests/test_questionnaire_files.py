"""B3: questionnaire files live in a folder on the server disk and only go out through the API."""
import importlib

import pytest

from app.api.core import questionnaire_attachments as attachment_core
from app.api.core.config import settings
from app.db.models.questionnaire_attachment import QuestionnaireAttachment
from tests.test_questionnaires import _guest, _published_token, _salon

PDF = b"%PDF-1.4\n" + b"0" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200


@pytest.fixture
def files_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    return tmp_path


def _reserve(client, guest, name="scan.pdf", content_type="application/pdf", size=len(PDF)):
    response = client.post(
        "/public/questionnaires/attachments",
        json={"filename": name, "content_type": content_type, "size_bytes": size},
        headers=guest,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _upload(client, guest, reserved, body=PDF, name="scan.pdf", content_type="application/pdf"):
    return client.post(reserved["upload_url"], files={"file": (name, body, content_type)}, headers=guest)


def test_s3_is_gone():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("app.api.core.s3")
    assert not hasattr(settings, "aws_bucket")


def test_uploads_are_unavailable_without_a_files_folder(client, make_user, headers_for, monkeypatch):
    monkeypatch.setattr(settings, "files_dir", "")
    salon = _salon(client, make_user, headers_for, "NoDir")
    guest = _guest(_published_token(client, salon)["token"])
    response = client.post(
        "/public/questionnaires/attachments",
        json={"filename": "scan.pdf", "content_type": "application/pdf", "size_bytes": 100},
        headers=guest,
    )
    assert response.status_code == 503, response.text


def test_the_guest_uploads_through_the_api_into_the_salon_folder(client, db, make_user, headers_for, files_dir):
    salon = _salon(client, make_user, headers_for, "DiskUp")
    guest = _guest(_published_token(client, salon)["token"])
    reserved = _reserve(client, guest)
    assert reserved["upload_url"] == f"/public/questionnaires/attachments/{reserved['attachment_id']}/file"
    assert reserved["upload_fields"] == {}

    uploaded = _upload(client, guest, reserved)
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["uploaded_at"] is not None
    assert uploaded.json()["size_bytes"] == len(PDF)

    row = db.get(QuestionnaireAttachment, reserved["attachment_id"])
    stored = files_dir / row.storage_key
    assert stored.read_bytes() == PDF
    assert row.storage_key.startswith(f"questionnaires/{salon['business']['id']}/{salon['visit']['id']}/")
    # nothing half-written is left next to it
    assert [p.name for p in stored.parent.iterdir()] == [stored.name]

    # the old two-step flow still answers: complete just confirms
    complete = client.post(f"/public/questionnaires/attachments/{reserved['attachment_id']}/complete", headers=guest)
    assert complete.status_code == 200, complete.text
    # one upload per reservation
    assert _upload(client, guest, reserved).status_code == 409


def test_complete_without_an_upload_is_missing(client, make_user, headers_for, files_dir):
    salon = _salon(client, make_user, headers_for, "DiskMissing")
    guest = _guest(_published_token(client, salon)["token"])
    reserved = _reserve(client, guest)
    complete = client.post(f"/public/questionnaires/attachments/{reserved['attachment_id']}/complete", headers=guest)
    assert complete.status_code == 409, complete.text


def test_the_content_must_be_what_was_reserved(client, make_user, headers_for, files_dir):
    salon = _salon(client, make_user, headers_for, "DiskType")
    guest = _guest(_published_token(client, salon)["token"])
    reserved = _reserve(client, guest)
    # a PNG (or a script) sent as the reserved PDF is refused and not kept
    assert _upload(client, guest, reserved, body=PNG).status_code == 422
    assert _upload(client, guest, reserved, body=b"<script>alert(1)</script>").status_code == 422
    assert not any(p.is_file() for p in files_dir.rglob("*"))
    assert _upload(client, guest, reserved).status_code == 200


def test_an_oversized_upload_is_refused_and_not_kept(client, make_user, headers_for, files_dir, monkeypatch):
    monkeypatch.setattr(attachment_core, "MAX_ATTACHMENT_BYTES", 100)
    salon = _salon(client, make_user, headers_for, "DiskBig")
    guest = _guest(_published_token(client, salon)["token"])
    reserved = _reserve(client, guest, size=50)
    response = _upload(client, guest, reserved, body=PDF)
    assert response.status_code == 413, response.text
    assert not any(p.is_file() for p in files_dir.rglob("*"))


def test_another_questionnaire_cannot_upload_into_a_reservation(client, make_user, headers_for, files_dir):
    salon = _salon(client, make_user, headers_for, "DiskOwner")
    reserved = _reserve(client, _guest(_published_token(client, salon)["token"]))
    other = _salon(client, make_user, headers_for, "DiskThief")
    stranger = _guest(_published_token(client, other)["token"])
    assert _upload(client, stranger, reserved).status_code == 404
    assert client.post(reserved["upload_url"], files={"file": ("scan.pdf", PDF, "application/pdf")}).status_code == 404


def test_staff_download_the_file_and_another_salon_does_not(client, make_user, headers_for, files_dir):
    salon = _salon(client, make_user, headers_for, "DiskDown")
    guest = _guest(_published_token(client, salon)["token"])
    reserved = _reserve(client, guest)
    assert _upload(client, guest, reserved).status_code == 200
    visit_id = salon["visit"]["id"]

    listed = client.get(f"/visits/{visit_id}/questionnaire/attachments", headers=salon["headers"])
    assert listed.status_code == 200, listed.text
    url = listed.json()[0]["url"]
    assert url == f"/visits/{visit_id}/questionnaire/attachments/{reserved['attachment_id']}/file"

    got = client.get(url, headers=salon["headers"])
    assert got.status_code == 200, got.text
    assert got.content == PDF
    assert got.headers["content-type"] == "application/pdf"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.headers["content-disposition"].startswith("attachment;")
    assert "no-store" in got.headers["cache-control"]

    other = _salon(client, make_user, headers_for, "DiskSpy")
    assert client.get(url, headers=other["headers"]).status_code == 403
    assert client.get(url).status_code == 401
    # an attachment id under someone else's visit is not found, even for the owner
    other_visit = other["visit"]["id"]
    assert client.get(
        f"/visits/{other_visit}/questionnaire/attachments/{reserved['attachment_id']}/file", headers=other["headers"]
    ).status_code == 404


def test_a_file_lost_from_the_disk_is_404_not_500(client, db, make_user, headers_for, files_dir):
    salon = _salon(client, make_user, headers_for, "DiskLost")
    guest = _guest(_published_token(client, salon)["token"])
    reserved = _reserve(client, guest)
    assert _upload(client, guest, reserved).status_code == 200
    row = db.get(QuestionnaireAttachment, reserved["attachment_id"])
    (files_dir / row.storage_key).unlink()
    url = f"/visits/{salon['visit']['id']}/questionnaire/attachments/{reserved['attachment_id']}/file"
    assert client.get(url, headers=salon["headers"]).status_code == 404
