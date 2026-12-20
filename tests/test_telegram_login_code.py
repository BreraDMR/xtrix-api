"""Second factor through the Xtrix service bot: after the password, a one-time code comes to the linked chat.

The code is made when the message is rendered for sending, so the outbox never holds it; tests render
the queued row to read it, like the bot user would. Telegram itself is never called.
"""
import re
from datetime import timedelta
from urllib.parse import urlparse

import pytest
from limits.storage import MemoryStorage
from limits.strategies import MovingWindowRateLimiter
from pydantic import SecretStr

from app.api.core import login_guard, notification_templates, telegram_bot
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.telegram_link import TelegramLink, TelegramLoginCode

SECRET = "webhook-secret-for-tests"
CHAT = 777000111
PASSWORD = "Str0ng!Pass-word"


@pytest.fixture(autouse=True)
def bot(monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_username", "XtrixTestBot")
    monkeypatch.setattr(settings, "telegram_bot_token", SecretStr("123:token"))
    monkeypatch.setattr(settings, "telegram_webhook_secret", SecretStr(SECRET))
    # sending right after the response would render the row before the test reads it
    monkeypatch.setattr(settings, "notification_immediate_delivery", False)


@pytest.fixture(autouse=True)
def own_login_throttle(monkeypatch):
    # a private counter store, so wrong codes here don't lock user 1 in the next test
    storage = MemoryStorage()
    monkeypatch.setattr(login_guard, "_strategy", MovingWindowRateLimiter(storage))
    yield
    if storage.timer:
        storage.timer.cancel()
    storage.reset()


_updates = iter(range(50_000, 10**6))


def start(client, token, chat_id=CHAT):
    body = {"update_id": next(_updates), "message": {
        "message_id": 1, "date": 0, "text": f"/start {token}", "chat": {"id": chat_id, "type": "private"},
        "from": {"id": chat_id, "is_bot": False, "first_name": "Ann", "language_code": "en"}}}
    r = client.post("/telegram/webhook", json=body, headers={"X-Telegram-Bot-Api-Secret-Token": SECRET})
    assert r.status_code == 200, r.text


def link_chat(client, headers, chat_id=CHAT):
    r = client.post("/telegram/link", headers=headers)
    assert r.status_code == 200, r.text
    start(client, urlparse(r.json()["url"]).query.removeprefix("start="), chat_id)


def code_rows(db, chat_id=CHAT):
    return (db.query(NotificationOutbox)
            .filter(NotificationOutbox.channel == "telegram", NotificationOutbox.recipient == str(chat_id),
                    NotificationOutbox.kind == "telegram_login_code")
            .order_by(NotificationOutbox.id).all())


def read_code(db, chat_id=CHAT):
    """Render the newest code message as the worker would and read the six digits from it."""
    db.expire_all()
    message = notification_templates.render_outbox_notification(db, code_rows(db, chat_id)[-1])
    db.commit()
    assert message.channel == "telegram" and message.recipient == str(chat_id)
    return re.search(r"\b(\d{6})\b", message.text).group(1)


def turn_on(client, db, headers):
    assert client.post("/telegram/2fa/code", headers=headers).status_code == 202
    r = client.put("/telegram/2fa", headers=headers, json={"enabled": True, "code": read_code(db)})
    assert r.status_code == 200, r.text
    return r


def login(client, user, code=None):
    body = {"email": user.email, "password": PASSWORD}
    if code is not None:
        body["totp_token"] = code
    return client.post("/users/login", json=body)


@pytest.fixture
def owner(make_user):
    return make_user("business_owner")


def test_login_codes_turn_on_only_with_a_code_from_the_bot(client, db, owner, headers_for):
    headers = headers_for(owner)
    link_chat(client, headers)
    assert client.get("/telegram/me", headers=headers).json()["login_codes"] is False

    assert client.post("/telegram/2fa/code", headers=headers).status_code == 202
    code = read_code(db)
    wrong = "000000" if code != "000000" else "111111"
    assert client.put("/telegram/2fa", headers=headers, json={"enabled": True, "code": wrong}).status_code == 400
    assert client.get("/telegram/me", headers=headers).json()["login_codes"] is False

    assert client.put("/telegram/2fa", headers=headers, json={"enabled": True, "code": code}).status_code == 200
    assert client.get("/telegram/me", headers=headers).json()["login_codes"] is True
    # only a keyed hash of the code is stored, and the outbox row holds no code at all
    assert all(code not in (row.code_hash or "") for row in db.query(TelegramLoginCode))
    assert all(code not in str(row.payload) for row in code_rows(db))


def test_codes_need_a_linked_chat(client, owner, headers_for):
    headers = headers_for(owner)
    assert client.post("/telegram/2fa/code", headers=headers).status_code == 409
    assert client.put("/telegram/2fa", headers=headers, json={"enabled": True, "code": "123456"}).status_code == 409


def test_login_waits_for_the_code_from_the_bot(client, db, owner, headers_for):
    link_chat(client, headers_for(owner))
    turn_on(client, db, headers_for(owner))

    first = login(client, owner)
    assert first.status_code == 200, first.text
    assert first.json()["requires_2fa"] is True and first.json()["second_factor"] == "telegram"
    assert not first.json().get("access_token")

    code = read_code(db)
    done = login(client, owner, code)
    assert done.status_code == 200, done.text
    assert done.json()["access_token"] and done.json()["requires_2fa"] is False
    # a code works once
    assert login(client, owner, code).status_code == 401


def test_a_wrong_password_sends_no_code(client, db, owner, headers_for):
    link_chat(client, headers_for(owner))
    turn_on(client, db, headers_for(owner))
    before = len(code_rows(db))
    r = client.post("/users/login", json={"email": owner.email, "password": "Wr0ng!Pass-word"})
    assert r.status_code == 401
    assert len(code_rows(db)) == before


def test_logging_in_again_within_a_minute_sends_one_message(client, db, owner, headers_for):
    link_chat(client, headers_for(owner))
    turn_on(client, db, headers_for(owner))
    before = len(code_rows(db))
    login(client, owner)
    login(client, owner)
    assert len(code_rows(db)) == before + 1


def test_five_wrong_codes_burn_the_code(client, db, owner, headers_for):
    link_chat(client, headers_for(owner))
    turn_on(client, db, headers_for(owner))
    login(client, owner)
    code = read_code(db)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert login(client, owner, wrong).status_code == 401
    # the login throttle may answer first (429); the code itself is dead either way
    assert login(client, owner, code).status_code in (401, 429)
    assert telegram_bot.check_code(db, owner.id, "login", code) is False


def test_an_old_code_does_not_log_in(client, db, owner, headers_for):
    link_chat(client, headers_for(owner))
    turn_on(client, db, headers_for(owner))
    login(client, owner)
    code = read_code(db)
    db.query(TelegramLoginCode).update({TelegramLoginCode.expires_at: utcnow() - timedelta(seconds=1)})
    db.commit()
    assert login(client, owner, code).status_code == 401


def test_a_setup_code_is_not_a_login_code(client, db, owner, headers_for):
    headers = headers_for(owner)
    link_chat(client, headers)
    turn_on(client, db, headers)
    assert client.post("/telegram/2fa/code", headers=headers).status_code == 202
    setup_code = read_code(db)
    login(client, owner)
    # the setup code was issued before the login asked for one, but it is for settings only
    assert login(client, owner, setup_code).status_code == 401


def test_the_chat_stays_while_login_codes_are_on(client, db, owner, make_user, headers_for):
    headers = headers_for(owner)
    link_chat(client, headers)
    turn_on(client, db, headers)

    assert client.delete("/telegram/me", headers=headers).status_code == 409
    # moving the codes to another chat needs turning them off first, with a code from this chat
    assert client.post("/telegram/link", headers=headers).status_code == 409

    stranger = make_user("business_owner")
    link_chat(client, headers_for(stranger))  # opened in the owner's chat
    link = db.query(TelegramLink).filter(TelegramLink.chat_id == CHAT).one()
    assert link.user_id == owner.id and link.login_codes is True


def test_turning_off_needs_a_code_too(client, db, owner, headers_for):
    headers = headers_for(owner)
    link_chat(client, headers)
    turn_on(client, db, headers)

    assert client.put("/telegram/2fa", headers=headers, json={"enabled": False, "code": "12345x"}).status_code in (400, 422)
    assert client.get("/telegram/me", headers=headers).json()["login_codes"] is True

    assert client.post("/telegram/2fa/code", headers=headers).status_code == 202
    r = client.put("/telegram/2fa", headers=headers, json={"enabled": False, "code": read_code(db)})
    assert r.status_code == 200, r.text
    plain = login(client, owner)
    assert plain.json()["requires_2fa"] is False and plain.json()["access_token"]
    assert client.delete("/telegram/me", headers=headers).status_code == 204
