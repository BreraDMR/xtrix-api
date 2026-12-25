"""XT-1167: once the answers are sent, the questionnaire link takes no more files."""
import pytest

from app.api.core.config import settings
from tests.test_questionnaire_files import PDF, _reserve, _upload
from tests.test_questionnaires import ANSWERS, _guest, _published_token, _salon


@pytest.fixture
def files_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    return tmp_path


def _submit(client, guest):
    response = client.post("/public/questionnaires/answers", json={"health_consent": True, "answers": ANSWERS}, headers=guest)
    assert response.status_code == 200, response.text


def test_no_new_reservation_after_the_answers(client, make_user, headers_for, files_dir):
    salon = _salon(client, make_user, headers_for, "AfterReserve")
    guest = _guest(_published_token(client, salon)["token"])
    assert _upload(client, guest, _reserve(client, guest)).status_code == 200
    _submit(client, guest)
    response = client.post(
        "/public/questionnaires/attachments",
        json={"filename": "late.pdf", "content_type": "application/pdf", "size_bytes": len(PDF)},
        headers=guest,
    )
    assert response.status_code == 409, response.text


def test_a_reservation_left_open_takes_no_file_after_the_answers(client, make_user, headers_for, files_dir):
    salon = _salon(client, make_user, headers_for, "AfterUpload")
    guest = _guest(_published_token(client, salon)["token"])
    reserved = _reserve(client, guest)
    _submit(client, guest)
    assert _upload(client, guest, reserved).status_code == 409
    assert not list(files_dir.rglob("*.pdf"))
