"""D10 (23.12): the salon's data goes to its owners on a schedule, as a zip.

Every 24, 12 or 6 hours is free; 4 hours and 15 minutes are paid and refused for now with the wording of
plan D10. Off for every salon by default, and nothing leaves at all until the platform switch
AUTO_EXPORT_DELIVERY_ENABLED is on (CLAUDE.md, duty exception p. 6). Health data and files stay out of it.
"""
import io
import zipfile
from datetime import datetime, timedelta

import pytest

from app.api.core import auto_export
from app.api.core.config import settings
from app.api.core.notification_transport import DeliveryResult
from app.db.models.business_audit_event import BusinessAuditEvent
from app.db.models.telegram_link import TelegramLink
from tests.tenant_world import build_tenant

URL = "/businesses/me/auto-export"
NOW = datetime(2026, 12, 23, 9, 0)


class FakeTransport:
    name = "fake"

    def __init__(self):
        self.sent = []

    def send(self, message):
        self.sent.append(message)
        return DeliveryResult("sent", self.name)


@pytest.fixture
def world(client, make_user, headers_for, monkeypatch):
    a = build_tenant(client, make_user, headers_for, "Autoa", "+420791")
    b = build_tenant(client, make_user, headers_for, "Autob", "+420792")
    transport = FakeTransport()
    monkeypatch.setattr(auto_export, "get_notification_transport", lambda: transport)
    return a, b, transport


def _on(client, tenant, **body):
    response = client.put(URL, json={"enabled": True, "interval_minutes": 1440, "channel": "email", **body},
                          headers=tenant["headers"])
    assert response.status_code == 200, response.text
    return response.json()


def test_off_by_default_and_only_free_intervals(client, make_user, headers_for, world):
    a, *_ = world
    body = client.get(URL, headers=a["headers"]).json()
    assert body == {"enabled": False, "interval_minutes": 1440, "channel": "email",
                    "delivery_enabled": False, "last_sent_at": None}

    assert _on(client, a, interval_minutes=360, channel="telegram")["interval_minutes"] == 360
    assert client.get(URL, headers=a["headers"]).json()["channel"] == "telegram"

    for paid in (240, 15):
        refused = client.put(URL, json={"enabled": True, "interval_minutes": paid, "channel": "email"},
                             headers=a["headers"])
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["detail"]["code"] == "auto_export_paid_interval"
        assert "Выберите любой другой интервал" in client.put(
            URL, json={"enabled": True, "interval_minutes": paid, "channel": "email"},
            headers={**a["headers"], "Accept-Language": "ru"}).json()["error"]["message"]
    assert client.get(URL, headers=a["headers"]).json()["interval_minutes"] == 360
    assert client.put(URL, json={"enabled": True, "interval_minutes": 100, "channel": "email"},
                      headers=a["headers"]).status_code == 422
    assert client.put(URL, json={"enabled": True, "interval_minutes": 1440, "channel": "sms"},
                      headers=a["headers"]).status_code == 422


def test_staff_cannot_read_or_change_it(client, make_user, headers_for, db, world):
    a, *_ = world
    from app.db.models.user import User
    staff = db.get(User, a["employee_user_id"])
    assert client.get(URL, headers=headers_for(staff)).status_code == 403
    assert client.put(URL, json={"enabled": True, "interval_minutes": 1440, "channel": "email"},
                      headers=headers_for(staff)).status_code == 403


def test_nothing_leaves_while_the_platform_switch_is_off(client, db, world, monkeypatch):
    a, b, transport = world
    _on(client, a)
    monkeypatch.setattr(settings, "auto_export_delivery_enabled", False)
    assert auto_export.run(db, now=NOW) == 0
    assert transport.sent == []


def test_zip_by_email_once_per_interval_without_health_data(client, db, world, monkeypatch):
    a, b, transport = world
    monkeypatch.setattr(settings, "auto_export_delivery_enabled", True)
    _on(client, a, interval_minutes=360)

    assert auto_export.run(db, now=NOW) == 1
    assert auto_export.run(db, now=NOW + timedelta(hours=1)) == 0       # same 6-hour slot
    [message] = transport.sent
    assert message.channel == "email" and message.recipient == a["owner"].email
    [attachment] = message.attachments
    assert attachment.filename.endswith(".zip") and attachment.content_type == "application/zip"
    names = set(zipfile.ZipFile(io.BytesIO(attachment.content)).namelist())
    assert {"clients.csv", "visits.csv", "services.csv"} <= names
    assert not names & {"medical_profiles.csv", "questionnaire_responses.csv", "questionnaire_attachments.csv",
                        "visit_photos.csv"}
    assert not any(name.startswith("files/") for name in names)
    clients_csv = zipfile.ZipFile(io.BytesIO(attachment.content)).read("clients.csv").decode("utf-8-sig")
    assert "Autoa Klientka" in clients_csv and "Autob Klientka" not in clients_csv

    assert auto_export.run(db, now=NOW + timedelta(hours=6)) == 1       # next slot
    assert len(transport.sent) == 2
    assert client.get(URL, headers=a["headers"]).json()["last_sent_at"] is not None

    events = db.query(BusinessAuditEvent).filter(BusinessAuditEvent.business_id == a["business"]["id"],
                                                 BusinessAuditEvent.action == "business.auto_export_sent").all()
    assert len(events) == 2 and events[0].changes["channel"] == "email"


def test_telegram_when_linked_otherwise_email(client, db, world, monkeypatch):
    a, b, transport = world
    monkeypatch.setattr(settings, "auto_export_delivery_enabled", True)
    _on(client, a, channel="telegram")
    _on(client, b, channel="telegram")
    db.add(TelegramLink(user_id=a["owner"].id, chat_id=777001))
    db.commit()

    assert auto_export.run(db, now=NOW) == 2
    by_owner = {m.recipient: m for m in transport.sent}
    assert by_owner["777001"].channel == "telegram" and by_owner["777001"].attachments
    assert by_owner[b["owner"].email].channel == "email"


def test_too_big_for_an_attachment_sends_a_note_instead(client, db, world, monkeypatch):
    a, b, transport = world
    monkeypatch.setattr(settings, "auto_export_delivery_enabled", True)
    monkeypatch.setattr(auto_export, "MAX_ATTACHMENT_BYTES", 10)
    _on(client, a)
    assert auto_export.run(db, now=NOW) == 1
    [message] = transport.sent
    assert message.attachments == ()
    # the "download it in Xtrix" note, in the owner's language (ru when none is set)
    assert message.text in {texts[2].format(salon="Autoa Salon") for texts in auto_export.TEXTS.values()}


def test_failed_delivery_is_tried_again_next_round(client, db, world, monkeypatch):
    a, b, transport = world
    monkeypatch.setattr(settings, "auto_export_delivery_enabled", True)
    _on(client, a)
    transport.send = lambda message: DeliveryResult("failed", "fake", error="boom")
    assert auto_export.run(db, now=NOW) == 0
    transport.send = FakeTransport.send.__get__(transport)
    assert auto_export.run(db, now=NOW + timedelta(minutes=10)) == 1
