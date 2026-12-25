"""LEGAL-06 (XT-648): the outbox, the security journal, assistant chats and questionnaire answers are erased
after their retention period. Erasing cannot be undone, so every period is off (0 = keep) until it is set."""
import uuid
from datetime import timedelta

import pytest

from app.api.core import retention
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.assistant_conversation import AssistantConversation
from app.db.models.audit_log import AuditLog
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.questionnaire_attachment import QuestionnaireAttachment
from app.db.models.questionnaire_response import QuestionnaireResponse
from tests.test_questionnaire_files import PDF, _reserve, _upload, files_dir  # noqa: F401 - fixture
from tests.test_questionnaires import ANSWERS, _guest, _published_token, _salon

NOW = utcnow()
DAYS = 30


def _world(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Retention")
    guest = _guest(_published_token(client, salon)["token"])
    _upload(client, guest, _reserve(client, guest))
    assert client.post("/public/questionnaires/answers", json={"health_consent": True, "answers": ANSWERS},
                       headers=guest).status_code == 200
    owner_id = salon["owner"].id if hasattr(salon["owner"], "id") else salon["owner"]["id"]
    old, edge = NOW - timedelta(days=DAYS, seconds=1), NOW - timedelta(days=DAYS) + timedelta(seconds=5)
    for status, created in (("sent", old), ("failed", old), ("pending", old), ("sent", edge)):
        db.add(NotificationOutbox(event_key=f"retention:{uuid.uuid4()}", kind="test", recipient="r@example.com",
                                  status=status, created_at=created, scheduled_at=created))
    for created in (old, edge):
        db.add(AuditLog(entity_type="user", entity_id=owner_id, action="login", created_at=created))
        db.add(AssistantConversation(owner_user_id=owner_id, client_request_id=uuid.uuid4(), request_hash="0" * 64,
                                     title="Chat", created_at=created, updated_at=created))
    db.flush()
    db.query(QuestionnaireResponse).update({"created_at": old})
    db.query(QuestionnaireAttachment).update({"created_at": old})
    db.commit()


def _counts(db):
    db.expire_all()
    return {"outbox": db.query(NotificationOutbox).filter(NotificationOutbox.kind == "test").count(),
            "audit": db.query(AuditLog).filter(AuditLog.action == "login", AuditLog.entity_type == "user").count(),
            "assistant": db.query(AssistantConversation).filter(AssistantConversation.title == "Chat").count(),
            "answers": db.query(QuestionnaireResponse).count(),
            "files": db.query(QuestionnaireAttachment).count()}


def test_nothing_is_erased_while_the_periods_are_off(client, db, make_user, headers_for, files_dir):  # noqa: F811
    _world(client, db, make_user, headers_for)
    before = _counts(db)
    assert retention.run(db, now=NOW) == {}
    assert _counts(db) == before


@pytest.mark.parametrize("setting", ["retention_outbox_days", "retention_audit_days", "retention_assistant_days",
                                     "retention_questionnaire_days"])
def test_each_period_erases_only_what_is_older(client, db, make_user, headers_for, files_dir, monkeypatch,  # noqa: F811
                                               setting):
    _world(client, db, make_user, headers_for)
    before = _counts(db)
    stored = list(files_dir.rglob("*.pdf"))
    monkeypatch.setattr(settings, setting, DAYS)
    retention.run(db, now=NOW)
    after = _counts(db)
    expected = dict(before)
    if setting == "retention_outbox_days":
        expected["outbox"] -= 2          # old sent and failed go, the unsent one and the one inside the period stay
    elif setting == "retention_audit_days":
        expected["audit"] -= 1
    elif setting == "retention_assistant_days":
        expected["assistant"] -= 1
    else:
        expected["answers"], expected["files"] = 0, 0
    assert after == expected
    assert bool(stored) and all(path.exists() for path in stored) == (setting != "retention_questionnaire_days")
