"""Visit messages reach a client's linked chat through the salon's own bot (C2, second slice).

A client who opened the salon's bot gets the same visit messages there as by email (and gets them
even without an email). Without a working salon bot the Telegram copy is skipped: the Xtrix service
bot is never used for clients, since a Telegram user id is the same for every bot.
"""
import base64
from datetime import datetime, timedelta

import pytest
import requests
import smtplib
from pydantic import SecretStr

from app.api.core import notification_events, notification_templates, notification_transport, notification_worker
from app.api.core.config import settings
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.client_telegram_link import ClientTelegramLink
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visit import Visit

KEY = "k1:" + base64.urlsafe_b64encode(b"M" * 32).decode().rstrip("=")
BOT = {"channel": "telegram", "provider": "telegram_bot", "sender": "@linie_bot",
       "credentials": {"bot_token": "123:salon-token"}}


class FakeSmtp:
    sent = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        pass

    def login(self, *args):
        pass

    def send_message(self, msg):
        FakeSmtp.sent.append(msg)
        return {}


class FakeResponse:
    status_code = 200

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


@pytest.fixture
def live(monkeypatch):
    calls = []

    def post(url, json=None, timeout=None, **kwargs):
        method = url.rsplit("/", 1)[1]
        calls.append((url, json or {}))
        if method == "getMe":
            return FakeResponse({"ok": True, "result": {"username": "linie_bot"}})
        if method == "sendMessage":
            return FakeResponse({"ok": True, "result": {"message_id": 42}})
        return FakeResponse({"ok": True, "result": True})

    FakeSmtp.sent = []
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(KEY))
    monkeypatch.setattr(settings, "notification_transport", "live")
    monkeypatch.setattr(settings, "notification_immediate_delivery", False)
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "email_provider", "smtp")
    monkeypatch.setattr(settings, "smtp_host", "smtp.xtrix.example")
    monkeypatch.setattr(settings, "smtp_from", "noreply@xtrix.cz")
    monkeypatch.setattr(settings, "public_api_url", "https://api.xtrix.example")
    # the service bot is configured too: it must never get a client's message
    monkeypatch.setattr(settings, "telegram_bot_token", SecretStr("999:service-token"))
    monkeypatch.setattr(notification_transport, "_transport", None)
    yield calls
    monkeypatch.setattr(notification_transport, "_transport", None)


def _ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.fixture
def salon(client, make_user, headers_for, live):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Linie", "business_type": "salon",
                                                     "timezone": "Europe/Prague"}, headers=h))
    _ok(client.put("/businesses/me/notification-settings", json={"is_enabled": True}, headers=h))
    service = _ok(client.post("/services/", json={"name": "Manikura", "price": 500, "duration_minutes": 60,
                                                  "specialist_id": owner.id}, headers=h))
    return {"owner": owner, "headers": h, "business_id": business["id"], "service_id": service["id"]}


def _bot(client, salon, check=True):
    account_id = _ok(client.put("/channels/accounts", json=BOT, headers=salon["headers"]))["id"]
    if check:
        assert _ok(client.post(f"/channels/accounts/{account_id}/test", headers=salon["headers"]))["result"] == "sent"
    return account_id


def _client(client, db, salon, email="jana@seznam.cz", chat_id=555):
    body = {"full_name": "Jana Nova", **({"contact_email": email} if email else {"contact_phone": "+420777123123"})}
    person = _ok(client.post("/clients/", json=body, headers=salon["headers"]))
    if chat_id:
        db.add(ClientTelegramLink(business_id=salon["business_id"], client_id=person["id"], chat_id=chat_id))
        db.commit()
    return person["id"]


def _visit(client, salon, client_id, days=3):
    start = (datetime.utcnow() + timedelta(days=days)).replace(hour=9, minute=0, second=0, microsecond=0)
    return _ok(client.post("/visits/", json={"client_id": client_id, "specialist_id": salon["owner"].id,
                                             "service_id": salon["service_id"], "date_start": start.isoformat(),
                                             "date_end": (start + timedelta(hours=1)).isoformat(), "price": 500},
                           headers=salon["headers"]))


def _rows(db, visit_id):
    db.expire_all()
    return db.query(NotificationOutbox).filter(NotificationOutbox.visit_id == visit_id).order_by(NotificationOutbox.id).all()


def _deliver(db):
    return notification_worker.run_once(db, lambda row: notification_templates.send_outbox_message(db, row))


def _sent_to_bot(calls, token):
    return [body for url, body in calls if url.endswith(f"/bot{token}/sendMessage")]


def test_a_linked_client_gets_the_visit_message_in_the_salons_bot(client, db, live, salon):
    _bot(client, salon)
    visit = _visit(client, salon, _client(client, db, salon))
    created = [(r.channel, r.kind) for r in _rows(db, visit["id"]) if r.kind == "booking_created"]
    assert sorted(created) == [("email", "booking_created"), ("telegram", "booking_created")]

    _deliver(db)
    messages = _sent_to_bot(live, "123:salon-token")
    assert [m["chat_id"] for m in messages] == [555]
    # the same text as the email, with the Xtrix line and no HTML
    assert "Jana Nova" in messages[0]["text"] and messages[0]["text"].rstrip().endswith(tuple(notification_templates.FOOTER.values()))
    assert _sent_to_bot(live, "999:service-token") == []
    assert len(FakeSmtp.sent) == 1


def test_the_reminder_has_a_telegram_copy_that_follows_the_visit(client, db, live, salon):
    _bot(client, salon)
    visit = _visit(client, salon, _client(client, db, salon))
    reminders = {r.channel: r for r in _rows(db, visit["id"]) if r.kind == "booking_reminder"}
    assert set(reminders) == {"email", "telegram"}
    telegram = reminders["telegram"]
    assert telegram.recipient == "555" and telegram.event_key.endswith(":tg")
    assert notification_events.reminder_still_due(db, telegram)

    # moving the visit cancels both copies of the old reminder
    row = db.get(Visit, visit["id"])
    notification_events.cancel_pending_reminders(db, row.id)
    db.commit()
    db.refresh(telegram)
    assert telegram.status == "cancelled"


def test_a_client_without_email_still_gets_telegram(client, db, live, salon):
    _bot(client, salon)
    visit = _visit(client, salon, _client(client, db, salon, email=None))
    channels = {(r.channel, r.kind) for r in _rows(db, visit["id"])}
    assert ("telegram", "booking_created") in channels and ("telegram", "booking_reminder") in channels
    assert not any(channel == "email" for channel, _ in channels)


def test_an_unlinked_client_gets_no_telegram_row(client, db, live, salon):
    _bot(client, salon)
    visit = _visit(client, salon, _client(client, db, salon, chat_id=None))
    assert {r.channel for r in _rows(db, visit["id"])} == {"email"}


def test_without_a_working_bot_the_copy_is_skipped_and_the_service_bot_stays_out(client, db, live, salon):
    account_id = _bot(client, salon)
    visit = _visit(client, salon, _client(client, db, salon))
    # the owner put in a new token and never checked it
    row = db.get(BusinessChannelAccount, account_id)
    row.status, row.webhook_secret_hash = "unverified", None
    db.commit()
    live.clear()
    _deliver(db)
    tg = [r for r in _rows(db, visit["id"]) if r.channel == "telegram" and r.kind == "booking_created"][0]
    assert (tg.status, tg.last_error) == ("skipped", "salon_bot_unavailable")
    assert _sent_to_bot(live, "999:service-token") == [] and _sent_to_bot(live, "123:salon-token") == []


def test_the_pilot_keeps_salon_telegram_off(client, db, live, salon, monkeypatch):
    _bot(client, salon)
    visit = _visit(client, salon, _client(client, db, salon))
    monkeypatch.setattr(settings, "pilot_mode_enabled", True)
    monkeypatch.setattr(settings, "pilot_email_delivery_enabled", True)
    live.clear()
    _deliver(db)
    assert _sent_to_bot(live, "123:salon-token") == [] and _sent_to_bot(live, "999:service-token") == []
