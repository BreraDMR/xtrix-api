"""The Xtrix service bot: a staff account links its Telegram chat through a one-time link from Xtrix,
the bot answers through the outbox, platform admins get alerts there.

Telegram is never called: the webhook gets hand-made updates, the transport a fake requests.post.
"""
from datetime import timedelta
from urllib.parse import urlparse

import pytest
import requests
from pydantic import SecretStr

from app.api.core import notification_templates, notification_transport, notification_worker, telegram_bot
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.notification_transport import DeliveryResult, OutboundMessage
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.telegram_link import TelegramLink, TelegramLinkToken

SECRET = "webhook-secret-for-tests"
CHAT = 555000111


@pytest.fixture(autouse=True)
def bot(monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_username", "XtrixTestBot")
    monkeypatch.setattr(settings, "telegram_bot_token", SecretStr("123:token"))
    monkeypatch.setattr(settings, "telegram_webhook_secret", SecretStr(SECRET))


_updates = iter(range(1000, 10**6))


def update(text, chat_id=CHAT, language="en", update_id=None, chat_type="private"):
    return {"update_id": update_id if update_id is not None else next(_updates), "message": {
        "message_id": 1, "date": 0, "text": text,
        "chat": {"id": chat_id, "type": chat_type},
        "from": {"id": chat_id, "is_bot": False, "first_name": "Ann", "username": "ann_tg", "language_code": language},
    }}


def hook(client, body, secret=SECRET):
    headers = {"X-Telegram-Bot-Api-Secret-Token": secret} if secret is not None else {}
    return client.post("/telegram/webhook", json=body, headers=headers)


def link_token(client, headers):
    r = client.post("/telegram/link", headers=headers)
    assert r.status_code == 200, r.text
    url = urlparse(r.json()["url"])
    assert url.netloc == "t.me" and url.path == "/XtrixTestBot"
    return url.query.removeprefix("start=")


def replies(db, chat_id=CHAT):
    return [row.payload["text"] for row in db.query(NotificationOutbox)
            .filter(NotificationOutbox.channel == "telegram", NotificationOutbox.recipient == str(chat_id))
            .order_by(NotificationOutbox.id)]


def test_a_one_time_link_ties_the_chat_to_the_account(client, db, auth_headers, test_user):
    token = link_token(client, auth_headers)
    assert db.query(TelegramLinkToken).one().token_hash != token  # only the hash is kept

    assert hook(client, update(f"/start {token}")).status_code == 200

    status = client.get("/telegram/me", headers=auth_headers).json()
    assert status["linked"] is True and status["username"] == "ann_tg"
    assert db.query(TelegramLink).one().user_id == test_user.id
    assert len(replies(db)) == 1


def test_a_used_or_expired_link_links_nothing(client, db, auth_headers):
    token = link_token(client, auth_headers)
    hook(client, update(f"/start {token}"))
    client.delete("/telegram/me", headers=auth_headers)

    hook(client, update(f"/start {token}", chat_id=CHAT + 1))
    old = link_token(client, auth_headers)
    db.query(TelegramLinkToken).update({TelegramLinkToken.expires_at: utcnow() - timedelta(minutes=1)})
    db.commit()
    hook(client, update(f"/start {old}", chat_id=CHAT + 2))
    hook(client, update("/start not-a-token", chat_id=CHAT + 3))

    assert db.query(TelegramLink).count() == 0
    assert client.get("/telegram/me", headers=auth_headers).json()["linked"] is False
    # every stranger still gets told where to link
    assert all(len(replies(db, chat)) == 1 for chat in (CHAT + 1, CHAT + 2, CHAT + 3))


def test_the_webhook_needs_the_secret(client, db, auth_headers, monkeypatch):
    token = link_token(client, auth_headers)
    assert hook(client, update(f"/start {token}"), secret=None).status_code == 403
    assert hook(client, update(f"/start {token}"), secret="wrong").status_code == 403
    monkeypatch.setattr(settings, "telegram_webhook_secret", SecretStr(""))
    # without a configured secret the endpoint does not exist at all
    assert hook(client, update(f"/start {token}"), secret="").status_code == 404
    assert db.query(TelegramLink).count() == 0 and replies(db) == []


def test_a_repeated_update_is_handled_once(client, db):
    body = update("hello", update_id=42)
    assert hook(client, body).status_code == 200
    assert hook(client, body).status_code == 200
    assert len(replies(db)) == 1


@pytest.mark.parametrize("body", [{}, {"update_id": 7}, {"update_id": 8, "message": {"chat": "x"}},
                                  {"update_id": 9, "edited_message": {}}, []])
def test_odd_updates_are_accepted_and_ignored(client, db, body):
    assert hook(client, body).status_code == 200
    assert replies(db) == []


def test_group_chats_are_ignored(client, db, auth_headers):
    token = link_token(client, auth_headers)
    hook(client, update(f"/start {token}", chat_id=-100, chat_type="group"))
    assert db.query(TelegramLink).count() == 0 and replies(db, -100) == []


def test_the_reply_speaks_the_users_language(client, db):
    hook(client, update("hi", chat_id=1, language="ru"))
    hook(client, update("hi", chat_id=2, language="cs"))
    hook(client, update("hi", chat_id=3, language="de"))
    assert replies(db, 1) != replies(db, 3) and replies(db, 2) != replies(db, 3)


def test_one_chat_belongs_to_one_account(client, db, make_user, headers_for):
    first, second = make_user("business_owner"), make_user("specialist")
    hook(client, update(f"/start {link_token(client, headers_for(first))}"))
    hook(client, update(f"/start {link_token(client, headers_for(second))}"))
    links = db.query(TelegramLink).all()
    assert [(link.user_id, link.chat_id) for link in links] == [(second.id, CHAT)]


def test_unlink(client, db, auth_headers):
    hook(client, update(f"/start {link_token(client, auth_headers)}"))
    assert client.delete("/telegram/me", headers=auth_headers).status_code == 204
    assert db.query(TelegramLink).count() == 0


def test_no_link_without_a_configured_bot(client, auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_username", "")
    assert client.post("/telegram/link", headers=auth_headers).status_code == 503
    assert client.get("/telegram/me", headers=auth_headers).json()["bot_username"] is None


def test_platform_alerts_go_to_linked_admins_only(client, db, make_user, headers_for):
    admin, owner = make_user("admin"), make_user("business_owner")
    hook(client, update(f"/start {link_token(client, headers_for(admin))}", chat_id=11))
    hook(client, update(f"/start {link_token(client, headers_for(owner))}", chat_id=22))

    telegram_bot.queue_platform_alert(db, "disk 91 %", key="disk:2026-12-01")
    telegram_bot.queue_platform_alert(db, "disk 91 %", key="disk:2026-12-01")
    db.commit()

    assert replies(db, 11)[-1] == "disk 91 %" and replies(db, 11).count("disk 91 %") == 1
    assert "disk 91 %" not in replies(db, 22)


def test_the_worker_delivers_a_bot_message(client, db, monkeypatch):
    hook(client, update("hi"))
    sent = []

    class Live:
        name = "live"

        def send(self, message):
            sent.append(message)
            return DeliveryResult("sent", "telegram", provider_message_id="9")

    monkeypatch.setattr(notification_templates, "get_notification_transport", lambda: Live())
    stats = notification_worker.run_once(db, lambda row: notification_templates.send_outbox_message(db, row),
                                         now=utcnow() + timedelta(seconds=5))
    assert stats["sent"] == 1
    assert sent[0].channel == "telegram" and sent[0].recipient == str(CHAT) and sent[0].text


class _Response:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def test_the_transport_calls_send_message(monkeypatch):
    calls = []
    monkeypatch.setattr(requests, "post", lambda url, json, timeout: calls.append((url, json))
                        or _Response(200, {"ok": True, "result": {"message_id": 77}}))
    result = notification_transport.TelegramBotTransport().send(
        OutboundMessage(channel="telegram", recipient=str(CHAT), text="Hello"))
    assert result == DeliveryResult("sent", "telegram", provider_message_id="77")
    assert calls == [("https://api.telegram.org/bot123:token/sendMessage", {"chat_id": CHAT, "text": "Hello"})]


@pytest.mark.parametrize("response,expected", [
    (_Response(403, {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"}),
     DeliveryResult("skipped", "telegram", error="telegram_blocked")),
    (_Response(429, {"ok": False, "error_code": 429}), DeliveryResult("failed", "telegram", error="telegram_http:429")),
])
def test_the_transport_maps_errors(monkeypatch, response, expected):
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: response)
    result = notification_transport.TelegramBotTransport().send(
        OutboundMessage(channel="telegram", recipient=str(CHAT), text="Hello"))
    assert result == expected


def test_no_token_no_call(monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_token", SecretStr(""))
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: pytest.fail("network call"))
    result = notification_transport.TelegramBotTransport().send(
        OutboundMessage(channel="telegram", recipient=str(CHAT), text="Hello"))
    assert result.status == "skipped"


def test_live_transport_routes_telegram_and_pilot_mode_keeps_it_off(monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: _Response(200, {"ok": True, "result": {"message_id": 1}}))
    message = OutboundMessage(channel="telegram", recipient=str(CHAT), text="Hello")
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    assert notification_transport.LiveNotificationTransport().send(message).status == "sent"
    monkeypatch.setattr(settings, "pilot_mode_enabled", True)
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: pytest.fail("network call"))
    assert notification_transport.LiveNotificationTransport().send(message).status == "skipped"
