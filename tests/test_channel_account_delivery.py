"""Client messages leave through the salon's own verified account (C1, slice 2).

Only client-facing kinds of a salon (visit messages, campaigns, waitlist, portal login) on email,
SMS or WhatsApp. Until the owner's test message went through, the platform transport sends as
before. Capture mode and the pilot gate stay in front: no live send appears through this path.
"""
import base64

import pytest
import requests
import smtplib
from pydantic import SecretStr

from app.api.core import notification_templates, notification_transport
from app.api.core.config import settings
from app.api.core.notification_transport import OutboundMessage
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.notification_outbox import NotificationOutbox

KEY = "k1:" + base64.urlsafe_b64encode(b"K" * 32).decode().rstrip("=")
SMTP = {"channel": "email", "provider": "smtp", "sender": "hello@linie.example",
        "credentials": {"host": "smtp.linie.example", "port": "2525", "username": "hello", "password": "salon-pass"}}
SMS = {"channel": "sms", "provider": "twilio", "sender": "+420777000111",
       "credentials": {"account_sid": "ACsalon", "auth_token": "salon-token"}}


class FakeSmtp:
    sent: list = []
    logins: list = []
    hosts: list = []
    fail = False

    def __init__(self, host, port, timeout=None):
        FakeSmtp.hosts.append((host, port))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        pass

    def login(self, user, password):
        FakeSmtp.logins.append((user, password))

    def send_message(self, msg):
        if FakeSmtp.fail:
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")
        FakeSmtp.sent.append(msg)
        return {}


class FakeResponse:
    status_code = 201

    def json(self):
        return {"sid": "SM1"}


@pytest.fixture
def live(monkeypatch):
    FakeSmtp.sent, FakeSmtp.logins, FakeSmtp.hosts, FakeSmtp.fail = [], [], [], False
    posts = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(requests, "post", lambda url, **kw: posts.append((url, kw)) or FakeResponse())
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(KEY))
    monkeypatch.setattr(settings, "notification_transport", "live")
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "email_provider", "smtp")
    monkeypatch.setattr(settings, "smtp_host", "smtp.xtrix.example")
    monkeypatch.setattr(settings, "smtp_from", "noreply@xtrix.example")
    monkeypatch.setattr(settings, "twilio_sid", "ACplatform")
    monkeypatch.setattr(settings, "twilio_token", "platform-token")
    monkeypatch.setattr(settings, "twilio_from", "+420600000000")
    monkeypatch.setattr(notification_transport, "_transport", None)
    yield posts
    monkeypatch.setattr(notification_transport, "_transport", None)


@pytest.fixture
def owner(client, make_user, headers_for):
    user = make_user("business_owner", email="owner.linie@example.com", phone="+420777123456")
    headers = headers_for(user)
    r = client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers)
    assert r.status_code in (200, 201), r.text
    return {"user": user, "headers": headers, "business_id": r.json()["id"]}


def _account(client, owner, payload, verified=True, db=None):
    r = client.put("/channels/accounts", json=payload, headers=owner["headers"])
    assert r.status_code == 200, r.text
    if verified:
        row = db.get(BusinessChannelAccount, r.json()["id"])
        row.status = "verified"
        db.commit()
    return r.json()["id"]


def _row(db, business_id, kind="booking_reminder", channel="email", recipient="client@example.com"):
    row = NotificationOutbox(business_id=business_id, event_key=f"{kind}:{channel}:{recipient}", kind=kind,
                             channel=channel, recipient=recipient, payload={})
    db.add(row)
    db.commit()
    return row


@pytest.fixture
def rendered(monkeypatch):
    def render(db, row):
        return OutboundMessage(channel=row.channel, recipient=row.recipient, subject="Reminder", text="See you")
    monkeypatch.setattr(notification_templates, "render_outbox_notification", render)


def test_a_reminder_leaves_through_the_salons_verified_smtp(client, db, live, owner, rendered):
    _account(client, owner, SMTP, db=db)
    result = notification_templates.send_outbox_message(db, _row(db, owner["business_id"]))
    assert result.status == "sent" and result.provider == "salon_smtp"
    assert FakeSmtp.hosts == [("smtp.linie.example", 2525)]
    assert FakeSmtp.logins == [("hello", "salon-pass")]
    msg = FakeSmtp.sent[0]
    assert msg["From"] == "Linie <hello@linie.example>" and msg["To"] == "client@example.com"


def test_an_unverified_account_leaves_the_platform_sender_in_place(client, db, live, owner, rendered):
    _account(client, owner, SMTP, verified=False)
    result = notification_templates.send_outbox_message(db, _row(db, owner["business_id"]))
    assert result.status == "sent" and result.provider == "smtp"
    assert FakeSmtp.hosts == [("smtp.xtrix.example", settings.smtp_port)]


def test_platform_messages_never_use_the_salon_account(client, db, live, owner, rendered):
    _account(client, owner, SMTP, db=db)
    # the owner's own mail about a join request comes from the platform
    notification_templates.send_outbox_message(db, _row(db, owner["business_id"], kind="telegram_join_request"))
    notification_templates.send_outbox_message(db, _row(db, None, kind="password_reset", recipient="x@example.com"))
    assert [host for host, _ in FakeSmtp.hosts] == ["smtp.xtrix.example", "smtp.xtrix.example"]


def test_an_sms_leaves_through_the_salons_twilio(client, db, live, owner, rendered):
    _account(client, owner, SMS, db=db)
    result = notification_templates.send_outbox_message(
        db, _row(db, owner["business_id"], channel="sms", recipient="+420777999888"))
    assert result.status == "sent" and result.provider == "salon_twilio"
    url, kw = live[0]
    assert "/Accounts/ACsalon/" in url
    assert kw["auth"] == ("ACsalon", "salon-token") and kw["data"]["From"] == "+420777000111"


def test_capture_mode_wins_over_the_salon_account(client, db, live, owner, rendered, monkeypatch):
    monkeypatch.setattr(settings, "notification_transport", "capture")
    monkeypatch.setattr(notification_transport, "_transport", None)
    _account(client, owner, SMTP, db=db)
    result = notification_templates.send_outbox_message(db, _row(db, owner["business_id"]))
    assert result.status == "captured"
    assert FakeSmtp.hosts == []


def test_the_pilot_keeps_salon_sms_off(client, db, live, owner, rendered, monkeypatch):
    monkeypatch.setattr(settings, "pilot_mode_enabled", True)
    monkeypatch.setattr(settings, "pilot_email_delivery_enabled", True)
    _account(client, owner, SMS, db=db)
    result = notification_templates.send_outbox_message(
        db, _row(db, owner["business_id"], channel="sms", recipient="+420777999888"))
    assert result.status == "skipped" and live == []


def test_the_owner_test_message_verifies_the_account(client, db, live, owner):
    account_id = _account(client, owner, SMTP, verified=False)
    r = client.post(f"/channels/accounts/{account_id}/test", headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["result"] == "sent" and r.json()["account"]["status"] == "verified"
    # only to the owner's own address: the test can't be pointed at anyone else
    assert FakeSmtp.sent[0]["To"] == "owner.linie@example.com"


def test_a_failed_test_message_marks_the_account(client, db, live, owner):
    FakeSmtp.fail = True
    account_id = _account(client, owner, SMTP, verified=False)
    r = client.post(f"/channels/accounts/{account_id}/test", headers=owner["headers"])
    assert r.status_code == 200
    body = r.json()
    assert body["result"] == "failed" and body["account"]["status"] == "failed"
    assert body["account"]["last_error"] == "smtp_error:SMTPAuthenticationError"
    assert "salon-pass" not in r.text


def test_a_captured_test_message_proves_nothing(client, db, live, owner, monkeypatch):
    monkeypatch.setattr(settings, "notification_transport", "capture")
    monkeypatch.setattr(notification_transport, "_transport", None)
    account_id = _account(client, owner, SMTP, verified=False)
    body = client.post(f"/channels/accounts/{account_id}/test", headers=owner["headers"]).json()
    assert body["result"] == "captured" and body["account"]["status"] == "unverified"


def test_someone_elses_account_can_not_be_tested(client, db, live, owner, make_user, headers_for):
    account_id = _account(client, owner, SMTP, verified=False)
    stranger = make_user("business_owner")
    sh = headers_for(stranger)
    client.post("/businesses/", json={"name": "Jiny", "business_type": "salon"}, headers=sh)
    assert client.post(f"/channels/accounts/{account_id}/test", headers=sh).status_code == 404
    assert FakeSmtp.sent == []
