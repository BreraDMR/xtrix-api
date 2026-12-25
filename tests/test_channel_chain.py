"""The channel chain for visit messages (C4, decision 23.12).

A salon lists the channels a visit message may fall back to (WhatsApp, SMS - through its own verified accounts
only). A client with neither an e-mail nor a chat with the salon's bot gets the message on the first of them; a
message that failed, came back undelivered, or (WhatsApp 15 min, SMS 30 min) got no delivery report goes on to
the next. An e-mail or a Telegram message the provider took counts as reached. It sends to real people at the
salon's cost, so it stays off until CHANNEL_CHAIN_DELIVERY_ENABLED is on (Damir) and the salon switches it on.
"""
import base64
from datetime import timedelta

import pytest
import requests
from pydantic import SecretStr

from app.api.core import channel_chain, notification_events, notification_templates, notification_transport, notification_worker
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.business import Business
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.business_feature import BusinessFeature
from app.db.models.client import Client
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visit import Visit

KEY = "k1:" + base64.urlsafe_b64encode(b"C" * 32).decode().rstrip("=")
SMS = {"channel": "sms", "provider": "bulkgate", "sender": "Linie",
       "credentials": {"application_id": "123", "application_token": "bulk-token"}}
WHATSAPP = {"channel": "whatsapp", "provider": "twilio", "sender": "+420777000111",
            "credentials": {"account_sid": "AC" + "1" * 32, "auth_token": "twilio-token"}}
PHONE = "+420777555444"


class FakeResponse:
    status_code = 200
    text = ""

    def json(self):
        return {"data": {"status": "accepted", "sms_id": "bg-1"}, "sid": "SM" + "a" * 32}


@pytest.fixture
def live(monkeypatch):
    posts = []
    monkeypatch.setattr(requests, "post", lambda url, **kw: posts.append((url, kw)) or FakeResponse())
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(KEY))
    monkeypatch.setattr(settings, "notification_transport", "live")
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "email_provider", "smtp")
    monkeypatch.setattr(settings, "smtp_host", "smtp.xtrix.example")
    monkeypatch.setattr(settings, "smtp_from", "noreply@xtrix.example")
    monkeypatch.setattr(settings, "public_api_url", "https://api.xtrix.example")
    monkeypatch.setattr(settings, "channel_chain_delivery_enabled", True)
    monkeypatch.setattr(notification_transport, "_transport", None)
    yield posts
    monkeypatch.setattr(notification_transport, "_transport", None)


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner", phone="+420777123456")
    headers = headers_for(owner)
    r = client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers)
    assert r.status_code in (200, 201), r.text
    business_id = r.json()["id"]
    r = client.put("/businesses/me/notification-settings", json={"is_enabled": True}, headers=headers)
    assert r.status_code == 200 and r.json()["is_enabled"], r.text
    return {"owner": owner, "headers": headers, "business_id": business_id}


def _account(client, db, salon, payload):
    r = client.put("/channels/accounts", json=payload, headers=salon["headers"])
    assert r.status_code == 200, r.text
    db.get(BusinessChannelAccount, r.json()["id"]).status = "verified"
    db.commit()


def _chain(client, salon, channels, enabled=True):
    return client.put("/businesses/me/channel-chain", json={"enabled": enabled, "channels": channels},
                      headers=salon["headers"])


def _visit(client, db, salon, email=None):
    # a new client each time: same phone would be the same card
    phone = PHONE[:-1] + str(db.query(Visit).count())
    payload = {"full_name": "Jana Nová", "contact_phone": phone, **({"contact_email": email} if email else {})}
    r = client.post("/clients/", json=payload, headers=salon["headers"])
    assert r.status_code in (200, 201), r.text
    # one specialist, so every visit gets its own hour
    start = utcnow() + timedelta(days=3, hours=db.query(Visit).count())
    visit = Visit(business_id=salon["business_id"], client_id=r.json()["id"], specialist_id=salon["owner"].id,
                  date_start=start, date_end=start + timedelta(hours=1), status="planned", price=500)
    db.add(visit)
    db.commit()
    business, person = db.get(Business, salon["business_id"]), db.get(Client, r.json()["id"])
    notification_events.queue_booking_created(db, business, visit, person)
    db.commit()
    return visit


def _rows(db, visit, kind="booking_created"):
    db.expire_all()
    return {row.event_key.removeprefix(f"visit:{visit.id}:created"): row for row in
            db.query(NotificationOutbox).filter_by(visit_id=visit.id, kind=kind)}


def test_the_salon_chooses_the_chain_from_its_verified_accounts(client, db, live, salon):
    assert _chain(client, salon, ["sms"]).status_code == 409  # no SMS account yet
    _account(client, db, salon, SMS)
    r = _chain(client, salon, ["sms"])
    assert r.status_code == 200, r.text
    body = client.get("/businesses/me/channel-chain", headers=salon["headers"]).json()
    assert body == {"enabled": True, "channels": ["sms"], "available": ["sms"], "delivery_enabled": True}
    assert _chain(client, salon, ["email"]).status_code == 422


def test_off_until_the_server_and_the_salon_switch_it_on(client, db, live, salon, monkeypatch):
    _account(client, db, salon, SMS)
    _chain(client, salon, ["sms"], enabled=False)
    assert _rows(db, _visit(client, db, salon)) == {}
    _chain(client, salon, ["sms"])
    monkeypatch.setattr(settings, "channel_chain_delivery_enabled", False)
    assert _rows(db, _visit(client, db, salon)) == {}


def test_a_client_without_email_gets_the_first_channel_of_the_chain(client, db, live, salon):
    _account(client, db, salon, SMS)
    _account(client, db, salon, WHATSAPP)
    _chain(client, salon, ["whatsapp", "sms"])
    visit = _visit(client, db, salon)
    rows = _rows(db, visit)
    assert list(rows) == [":chain:whatsapp"] and rows[":chain:whatsapp"].recipient == PHONE[:-1] + "0"
    reminders = _rows(db, visit, kind="booking_reminder")
    assert reminders and all(row.channel == "whatsapp" for row in reminders.values())


def _advance(db, now=None):
    count = channel_chain.advance(db, now or utcnow())
    db.commit()
    return count


def test_a_failed_email_goes_on_and_a_silent_whatsapp_too(client, db, live, salon):
    _account(client, db, salon, SMS)
    _account(client, db, salon, WHATSAPP)
    _chain(client, salon, ["whatsapp", "sms"])
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    rows = _rows(db, visit)
    assert list(rows) == [""]
    assert _advance(db) == 0  # the e-mail is still on its way
    rows[""].status, rows[""].last_error = "failed", "smtp_error"
    db.commit()
    assert _advance(db) == 1 and _advance(db) == 0
    whatsapp = _rows(db, visit)[":chain:whatsapp"]
    whatsapp.status, whatsapp.sent_at = "sent", utcnow() - timedelta(minutes=10)
    db.commit()
    assert _advance(db) == 0  # the delivery report may still come
    whatsapp.sent_at = utcnow() - timedelta(minutes=16)
    db.commit()
    assert _advance(db) == 1
    assert _rows(db, visit)[":chain:sms"].recipient == PHONE[:-1] + "0"


def test_reached_or_cancelled_messages_stay_where_they_are(client, db, live, salon):
    _account(client, db, salon, SMS)
    _chain(client, salon, ["sms"])
    sent = _visit(client, db, salon, email="jana@seznam.cz")
    _rows(db, sent)[""].status = "sent"
    cancelled = _visit(client, db, salon, email="olga@seznam.cz")
    _rows(db, cancelled)[""].status = "cancelled"
    undelivered = _visit(client, db, salon, email="eva@seznam.cz")
    row = _rows(db, undelivered)[""]
    row.status, row.delivery_status = "sent", "undelivered"
    # Gmail may have taken it after all; the worker never resends such a message, nor does the chain
    uncertain = _visit(client, db, salon, email="iva@seznam.cz")
    row = _rows(db, uncertain)[""]
    row.status, row.last_error = "failed", "gmail_delivery_uncertain"
    db.commit()
    assert _advance(db) == 1
    assert ":chain:sms" in _rows(db, undelivered) and list(_rows(db, sent)) == [""] and list(_rows(db, cancelled)) == [""]
    assert list(_rows(db, uncertain)) == [""]


def test_a_chain_message_leaves_only_through_the_salons_account(client, db, live, salon):
    _account(client, db, salon, SMS)
    _chain(client, salon, ["sms"])
    visit = _visit(client, db, salon)
    row = _rows(db, visit)[":chain:sms"]
    stats = notification_worker.run_once(db, lambda r: notification_templates.send_outbox_message(db, r), now=utcnow())
    db.refresh(row)
    assert row.status == "sent" and row.provider == "salon_bulkgate", (stats, row.last_error)
    assert any("bulkgate" in url for url, _ in live)
    # the account is gone: no platform sender takes over
    db.query(BusinessChannelAccount).delete()
    db.commit()
    other = _rows(db, _visit(client, db, salon))
    assert other == {}  # nothing to chain to any more


# C4: a client may prefer WhatsApp or SMS for visit messages (`clients.preferred_channel`). With the chain on,
# such a client gets a visit message on the preferred channel first, then the rest of the chain, the e-mail last.
# No preference, a channel the chain does not offer, or the chain off - everything as before.


def _preferring_visit(client, db, salon, *, email="jana@seznam.cz", preferred=None):
    phone = PHONE[:-1] + str(db.query(Visit).count())
    payload = {"full_name": "Jana Nová", "contact_phone": phone, "contact_email": email,
               **({"preferred_channel": preferred} if preferred else {})}
    r = client.post("/clients/", json=payload, headers=salon["headers"])
    assert r.status_code in (200, 201), r.text
    assert r.json()["preferred_channel"] == preferred
    start = utcnow() + timedelta(days=3, hours=db.query(Visit).count())
    visit = Visit(business_id=salon["business_id"], client_id=r.json()["id"], specialist_id=salon["owner"].id,
                  date_start=start, date_end=start + timedelta(hours=1), status="planned", price=500)
    db.add(visit)
    db.commit()
    notification_events.queue_booking_created(db, db.get(Business, salon["business_id"]), visit,
                                              db.get(Client, r.json()["id"]))
    db.commit()
    return visit


def test_the_preference_is_kept_and_cleared_on_the_card(client, db, live, salon):
    r = client.post("/clients/", json={"full_name": "Eva", "contact_phone": "+420777111222",
                                       "preferred_channel": "sms"}, headers=salon["headers"])
    assert r.status_code in (200, 201) and r.json()["preferred_channel"] == "sms"
    cid = r.json()["id"]
    r = client.put(f"/clients/{cid}", json={"preferred_channel": None}, headers=salon["headers"])
    assert r.status_code == 200 and r.json()["preferred_channel"] is None
    bad = client.put(f"/clients/{cid}", json={"preferred_channel": "pigeon"}, headers=salon["headers"])
    assert bad.status_code == 422


def test_a_preferred_channel_goes_first_then_the_chain_then_the_email(client, db, live, salon):
    _account(client, db, salon, SMS)
    _account(client, db, salon, WHATSAPP)
    _chain(client, salon, ["whatsapp", "sms"])
    visit = _preferring_visit(client, db, salon, preferred="sms")
    rows = _rows(db, visit)
    assert list(rows) == [":chain:sms"]
    rows[":chain:sms"].status, rows[":chain:sms"].last_error = "failed", "provider_error"
    db.commit()
    assert _advance(db) == 1
    whatsapp = _rows(db, visit)[":chain:whatsapp"]
    whatsapp.status, whatsapp.last_error = "failed", "provider_error"
    db.commit()
    assert _advance(db) == 1
    email = _rows(db, visit)[""]
    assert email.channel == "email" and email.recipient == "jana@seznam.cz"
    assert _advance(db) == 0


def test_without_the_chain_the_preference_changes_nothing(client, db, live, salon):
    _account(client, db, salon, SMS)
    _chain(client, salon, ["sms"], enabled=False)
    assert list(_rows(db, _preferring_visit(client, db, salon, preferred="sms"))) == [""]


def test_a_channel_the_chain_does_not_offer_changes_nothing(client, db, live, salon):
    _account(client, db, salon, SMS)
    _chain(client, salon, ["sms"])
    assert list(_rows(db, _preferring_visit(client, db, salon, preferred="whatsapp"))) == [""]
