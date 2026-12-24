"""Who opened a guest's questionnaire: health answers are a special category (GDPR art. 9)."""
from datetime import timedelta

from app.api.core.config import settings
from app.db.models.business_audit_event import BusinessAuditEvent
from tests.test_questionnaires import ANSWERS, _guest, _ok, _published_token, _salon


def _events(db, action):
    db.expire_all()
    return db.query(BusinessAuditEvent).filter_by(action=action).order_by(BusinessAuditEvent.id).all()


def _answered(client, make_user, headers_for, name="Log"):
    salon = _salon(client, make_user, headers_for, name)
    issued = _published_token(client, salon)
    guest = _guest(issued["token"])
    _ok(client.post("/public/questionnaires/answers", json={"health_consent": True, "answers": ANSWERS}, headers=guest), "answers")
    return salon, guest


def test_reading_answers_is_logged_once_an_hour_per_person(client, db, make_user, headers_for):
    salon, _guest_headers = _answered(client, make_user, headers_for)
    url = f"/visits/{salon['visit']['id']}/questionnaire"
    for _ in range(3):
        _ok(client.get(url, headers=salon["headers"]), "read")
    viewed = _events(db, "questionnaire.viewed")
    assert len(viewed) == 1
    event = viewed[0]
    submitted = _events(db, "questionnaire.submitted")[0]
    assert event.entity_type == "questionnaire" and event.entity_id == submitted.entity_id
    assert event.business_id == salon["business"]["id"]
    assert event.actor_name == "Log Owner"
    # no answer text in the journal
    assert "headache" not in str(event.changes)

    # an hour later the same person counts again
    event.created_at = event.created_at - timedelta(minutes=61)
    db.commit()
    _ok(client.get(url, headers=salon["headers"]), "read")
    assert len(_events(db, "questionnaire.viewed")) == 2


def test_pdf_and_file_downloads_are_logged(client, db, make_user, headers_for, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "files_dir", str(tmp_path))
    salon = _salon(client, make_user, headers_for, "Files")
    guest = _guest(_published_token(client, salon)["token"])
    visit_id = salon["visit"]["id"]
    # the guest attaches a file while filling the form, then sends it
    reserved = _ok(client.post("/public/questionnaires/attachments", json={
        "filename": "scan.pdf", "content_type": "application/pdf", "size_bytes": 100}, headers=guest), "reserve")
    pdf = b"%PDF-1.4\n" + b"0" * 200
    _ok(client.post(f"/public/questionnaires/attachments/{reserved['attachment_id']}/file",
                    files={"file": ("scan.pdf", pdf, "application/pdf")}, headers=guest), "upload")
    _ok(client.post("/public/questionnaires/answers", json={"health_consent": True, "answers": ANSWERS}, headers=guest), "answers")
    assert client.get(f"/visits/{visit_id}/questionnaire/pdf", headers=salon["headers"]).status_code == 200
    file_url = f"/visits/{visit_id}/questionnaire/attachments/{reserved['attachment_id']}/file"
    assert client.get(file_url, headers=salon["headers"]).status_code == 200

    downloaded = _events(db, "questionnaire.downloaded")
    assert [event.changes.get("file") for event in downloaded] == ["pdf", "attachment"]
    assert downloaded[1].changes.get("attachment_id") == reserved["attachment_id"]
    assert all(event.changes.get("visit_id") == visit_id for event in downloaded)


def test_a_refused_read_is_not_logged(client, db, make_user, headers_for):
    alpha, _ = _answered(client, make_user, headers_for, "Alpha")
    beta = _salon(client, make_user, headers_for, "Beta")
    response = client.get(f"/visits/{alpha['visit']['id']}/questionnaire", headers=beta["headers"])
    assert response.status_code in (403, 404)
    assert _events(db, "questionnaire.viewed") == []
