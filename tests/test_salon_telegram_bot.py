"""The salon's own Telegram bot (C2, first slice): checked, hooked up, and clients linked to it.

The owner's "test" for a bot asks Telegram who the bot is and registers the webhook with a secret;
a client opens the bot from the booking page with a one-time /start link and their chat is tied to
the client card of that salon only. Telegram is never called for real here.
"""
import base64
import hashlib

import pytest
import requests
from pydantic import SecretStr

from app.api.core import booking_manage_access, notification_transport
from app.api.core.config import settings
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.client_telegram_link import ClientTelegramLink
from app.db.models.visit import Visit

KEY = "k1:" + base64.urlsafe_b64encode(b"T" * 32).decode().rstrip("=")
BOT = {"channel": "telegram", "provider": "telegram_bot", "sender": "@linie_bot",
       "credentials": {"bot_token": "123:secret-token"}}


class FakeTelegram:
    def __init__(self):
        self.calls, self.username = [], "linie_bot"

    def post(self, url, json=None, timeout=None, **kwargs):
        method = url.rsplit("/", 1)[1]
        self.calls.append((url, method, json or {}))
        return FakeResponse({"ok": True, "result": {"username": self.username, "is_bot": True}}
                            if method == "getMe" else {"ok": True, "result": True})


class FakeResponse:
    status_code = 200

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


@pytest.fixture
def telegram(monkeypatch):
    fake = FakeTelegram()
    monkeypatch.setattr(requests, "post", fake.post)
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(KEY))
    monkeypatch.setattr(settings, "notification_transport", "live")
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "public_api_url", "https://api.xtrix.example")
    monkeypatch.setattr(notification_transport, "_transport", None)
    yield fake
    monkeypatch.setattr(notification_transport, "_transport", None)


def _ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.fixture
def salon(client, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=h))
    person = _ok(client.post("/clients/", json={"full_name": "Jana Nova", "contact_email": "jana@seznam.cz"}, headers=h))
    return {"owner": owner, "headers": h, "business_id": business["id"], "client_id": person["id"]}


def _bot(client, salon):
    return _ok(client.put("/channels/accounts", json=BOT, headers=salon["headers"]))["id"]


def _verified_bot(client, salon, telegram):
    account_id = _bot(client, salon)
    body = _ok(client.post(f"/channels/accounts/{account_id}/test", headers=salon["headers"]))
    assert body["result"] == "sent", body
    secret = [call[2] for call in telegram.calls if call[1] == "setWebhook"][-1]["secret_token"]
    return account_id, secret


def _manage_token(db, salon):
    from datetime import datetime, timedelta
    visit = Visit(business_id=salon["business_id"], client_id=salon["client_id"], specialist_id=salon["owner"].id,
                  date_start=datetime.utcnow() + timedelta(days=2), date_end=datetime.utcnow() + timedelta(days=2, hours=1),
                  status="planned", price=500)
    db.add(visit)
    db.flush()
    raw, _ = booking_manage_access.issue_token(db, visit)
    db.commit()
    return raw


def _start(client, account_id, secret, token, update_id=1, chat_id=555):
    return client.post(f"/public/telegram/salons/{account_id}/webhook",
                       headers={"X-Telegram-Bot-Api-Secret-Token": secret},
                       json={"update_id": update_id, "message": {
                           "message_id": 1, "text": f"/start {token}", "chat": {"id": chat_id, "type": "private"},
                           "from": {"id": chat_id, "username": "jana", "language_code": "cs"}}})


def test_the_owners_test_checks_the_bot_and_hooks_it_up(client, db, telegram, salon):
    account_id = _bot(client, salon)
    body = _ok(client.post(f"/channels/accounts/{account_id}/test", headers=salon["headers"]))
    assert body["result"] == "sent" and body["account"]["status"] == "verified"
    methods = [call[1] for call in telegram.calls]
    assert methods == ["getMe", "setWebhook"]
    assert all("/bot123:secret-token/" in call[0] for call in telegram.calls)
    hook = telegram.calls[1][2]
    assert hook["url"] == f"https://api.xtrix.example/public/telegram/salons/{account_id}/webhook"
    row = db.get(BusinessChannelAccount, account_id)
    db.refresh(row)
    # only the hash of the webhook secret is kept
    assert row.webhook_secret_hash == hashlib.sha256(hook["secret_token"].encode()).hexdigest()
    assert "secret-token" not in str(body)


def test_a_token_for_another_bot_fails_the_test(client, db, telegram, salon):
    telegram.username = "someone_else_bot"
    account_id = _bot(client, salon)
    body = _ok(client.post(f"/channels/accounts/{account_id}/test", headers=salon["headers"]))
    assert body["result"] == "failed" and body["error"] == "telegram_bot_mismatch"
    assert [call[1] for call in telegram.calls] == ["getMe"]


def test_without_a_public_api_address_the_bot_stays_unchecked(client, telegram, salon, monkeypatch):
    monkeypatch.setattr(settings, "public_api_url", "")
    account_id = _bot(client, salon)
    body = _ok(client.post(f"/channels/accounts/{account_id}/test", headers=salon["headers"]))
    assert (body["result"], body["error"]) == ("skipped", "public_api_url_not_set")
    assert body["account"]["status"] == "unverified" and telegram.calls == []


def test_a_client_links_their_chat_from_the_booking_page(client, db, telegram, salon):
    account_id, secret = _verified_bot(client, salon, telegram)
    raw = _manage_token(db, salon)
    link = _ok(client.post("/public/booking-management/telegram", headers={"X-Booking-Token": raw}))
    assert link["url"].startswith("https://t.me/linie_bot?start=")
    start = link["url"].split("start=")[1]
    assert len(start) <= 64

    answer = _ok(_start(client, account_id, secret, start))
    assert answer["method"] == "sendMessage" and answer["chat_id"] == 555
    row = db.query(ClientTelegramLink).one()
    assert (row.business_id, row.client_id, row.chat_id) == (salon["business_id"], salon["client_id"], 555)

    # the same link can't tie a second chat to the client
    again = _ok(_start(client, account_id, secret, start, update_id=2, chat_id=777))
    assert again["method"] == "sendMessage"
    assert db.query(ClientTelegramLink).count() == 1
    # Telegram resending the first update changes nothing
    assert _ok(_start(client, account_id, secret, start, update_id=1)) == {"ok": True}


def test_the_webhook_wants_the_secret_of_this_bot(client, db, telegram, salon):
    account_id, secret = _verified_bot(client, salon, telegram)
    assert _start(client, account_id, "wrong", "x").status_code == 403
    assert _start(client, account_id + 1000, secret, "x").status_code == 404


def test_no_link_without_a_working_bot(client, db, telegram, salon):
    _bot(client, salon)  # saved but never checked
    raw = _manage_token(db, salon)
    assert client.post("/public/booking-management/telegram", headers={"X-Booking-Token": raw}).status_code == 404


def test_a_start_link_of_another_salon_does_not_open_here(client, db, telegram, salon, make_user, headers_for):
    account_id, secret = _verified_bot(client, salon, telegram)
    other = make_user("business_owner")
    oh = headers_for(other)
    other_salon = {"owner": other, "headers": oh,
                   "business_id": _ok(client.post("/businesses/", json={"name": "Jiny", "business_type": "salon"},
                                                  headers=oh))["id"],
                   "client_id": None}
    other_salon["client_id"] = _ok(client.post("/clients/", json={"full_name": "Petra", "contact_email": "p@seznam.cz"},
                                               headers=oh))["id"]
    telegram.username = "jiny_bot"
    _ok(client.put("/channels/accounts", json={**BOT, "sender": "@jiny_bot"}, headers=oh))
    other_id = db.query(BusinessChannelAccount).filter_by(business_id=other_salon["business_id"]).one().id
    _ok(client.post(f"/channels/accounts/{other_id}/test", headers=oh))
    start = _ok(client.post("/public/booking-management/telegram",
                            headers={"X-Booking-Token": _manage_token(db, other_salon)}))["url"].split("start=")[1]
    # Jiny's link sent to Linie's bot: nobody gets linked
    _ok(_start(client, account_id, secret, start))
    assert db.query(ClientTelegramLink).count() == 0


def test_the_booking_page_knows_whether_the_salon_has_a_bot(client, db, telegram, salon):
    raw = _manage_token(db, salon)
    page = _ok(client.get("/public/booking-management", headers={"X-Booking-Token": raw}))
    assert page["telegram_available"] is False
    _verified_bot(client, salon, telegram)
    page = _ok(client.get("/public/booking-management", headers={"X-Booking-Token": raw}))
    assert page["telegram_available"] is True
