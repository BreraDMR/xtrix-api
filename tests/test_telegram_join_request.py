"""N1: someone without an Xtrix account asks the service bot to join a salon; a platform admin confirms it
with a button, then the salon owner hears about it and adds the person in Xtrix.

The chat itself never gets access: confirming only tells the owner. Telegram is never called.
"""
import pytest
import requests
from pydantic import SecretStr

from app.api.core import notification_templates, notification_transport
from app.api.core.config import settings
from app.api.core.notification_transport import OutboundMessage
from app.db.models.business import Business
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.telegram_link import TelegramJoinRequest, TelegramLink

SECRET = "webhook-secret-for-tests"
ASKER = 777000111
ADMIN_CHAT = 11
OWNER_CHAT = 22


@pytest.fixture(autouse=True)
def bot(monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_username", "XtrixTestBot")
    monkeypatch.setattr(settings, "telegram_bot_token", SecretStr("123:token"))
    monkeypatch.setattr(settings, "telegram_webhook_secret", SecretStr(SECRET))


_updates = iter(range(50_000, 10**6))


def message(text, chat_id=ASKER, language="en"):
    return {"update_id": next(_updates), "message": {
        "message_id": 1, "date": 0, "text": text,
        "chat": {"id": chat_id, "type": "private"},
        "from": {"id": chat_id, "is_bot": False, "first_name": "Eva", "username": "eva_tg", "language_code": language},
    }}


def press(data, chat_id=ADMIN_CHAT):
    return {"update_id": next(_updates), "callback_query": {
        "id": f"cb{chat_id}", "data": data,
        "from": {"id": chat_id, "is_bot": False, "first_name": "Adm", "language_code": "en"},
        "message": {"message_id": 5, "date": 0, "chat": {"id": chat_id, "type": "private"}},
    }}


def hook(client, body):
    r = client.post("/telegram/webhook", json=body, headers={"X-Telegram-Bot-Api-Secret-Token": SECRET})
    assert r.status_code == 200, r.text
    return r.json()


def rows(db, recipient, channel="telegram"):
    return (db.query(NotificationOutbox).filter(NotificationOutbox.channel == channel,
                                                NotificationOutbox.recipient == str(recipient))
            .order_by(NotificationOutbox.id).all())


def texts(db, chat_id):
    return [row.payload["text"] for row in rows(db, chat_id)]


def link(db, user, chat_id):
    db.add(TelegramLink(user_id=user.id, chat_id=chat_id, language="en"))
    db.commit()


@pytest.fixture
def world(db, make_user):
    admin = make_user("admin")
    owner = make_user("business_owner")
    salon = Business(name="Studio Lotos", business_type="salon")
    other = Business(name="Lotos Nails", business_type="salon")
    db.add_all([salon, other])
    db.flush()
    owner.business_id = salon.id
    db.commit()
    link(db, admin, ADMIN_CHAT)
    return {"admin": admin, "owner": owner, "salon": salon, "other": other}


def ask(client, name="Eva Nováková", salon="lotos", email="eva@example.com", chat_id=ASKER):
    for text in ("/join", name, salon, email):
        hook(client, message(text, chat_id=chat_id))


def buttons(row):
    return [button for line in row.payload.get("buttons", []) for button in line]


def test_a_stranger_files_a_request_and_admins_get_buttons(client, db, world):
    ask(client)

    request = db.query(TelegramJoinRequest).one()
    assert (request.full_name, request.salon_name, request.email, request.status) == (
        "Eva Nováková", "lotos", "eva@example.com", "pending")
    assert len(texts(db, ASKER)) == 4  # three questions and "sent"

    alert = rows(db, ADMIN_CHAT)[-1]
    assert "Eva Nováková" in alert.payload["text"] and "eva@example.com" in alert.payload["text"]
    offered = {button["data"] for button in buttons(alert)}
    # every salon whose name matches is offered, plus a decline
    assert offered == {f"join:ok:{request.id}:{world['salon'].id}", f"join:ok:{request.id}:{world['other'].id}",
                       f"join:no:{request.id}"}


def test_admin_confirms_and_the_owner_hears_about_it(client, db, world):
    link(db, world["owner"], OWNER_CHAT)
    ask(client)
    request = db.query(TelegramJoinRequest).one()

    answer = hook(client, press(f"join:ok:{request.id}:{world['salon'].id}"))

    # the button stops spinning through the webhook answer itself, no extra call to Telegram
    assert answer["method"] == "answerCallbackQuery" and answer["callback_query_id"] == f"cb{ADMIN_CHAT}"
    db.refresh(request)
    assert request.status == "approved" and request.business_id == world["salon"].id
    assert request.decided_by_user_id == world["admin"].id

    mail = rows(db, world["owner"].email, channel="email")
    assert len(mail) == 1 and mail[0].business_id == world["salon"].id
    rendered = notification_templates.render_outbox_notification(db, mail[0])
    assert "Eva Nováková" in rendered.text and "eva@example.com" in rendered.text and rendered.subject
    assert any("Eva Nováková" in text for text in texts(db, OWNER_CHAT))
    assert len(texts(db, ASKER)) == 5
    # the chat that asked still has no account and sees nothing
    assert db.query(TelegramLink).filter(TelegramLink.chat_id == ASKER).count() == 0


def test_the_second_press_changes_nothing(client, db, world, make_user):
    second_admin = make_user("admin")
    link(db, second_admin, 33)
    ask(client)
    request = db.query(TelegramJoinRequest).one()

    hook(client, press(f"join:ok:{request.id}:{world['salon'].id}"))
    hook(client, press(f"join:no:{request.id}", chat_id=33))

    db.refresh(request)
    assert request.status == "approved" and request.decided_by_user_id == world["admin"].id
    assert len(rows(db, world["owner"].email, channel="email")) == 1
    assert len(texts(db, ASKER)) == 5


def test_decline_tells_the_asker_and_nobody_else(client, db, world):
    ask(client)
    request = db.query(TelegramJoinRequest).one()

    hook(client, press(f"join:no:{request.id}"))

    db.refresh(request)
    assert request.status == "declined" and request.business_id is None
    assert rows(db, world["owner"].email, channel="email") == []
    assert len(texts(db, ASKER)) == 5


@pytest.mark.parametrize("who", ["owner", "stranger"])
def test_only_a_platform_admin_can_press(client, db, world, who):
    presser = OWNER_CHAT if who == "owner" else 999
    if who == "owner":
        link(db, world["owner"], OWNER_CHAT)
    ask(client)
    request = db.query(TelegramJoinRequest).one()

    hook(client, press(f"join:ok:{request.id}:{world['salon'].id}", chat_id=presser))

    db.refresh(request)
    assert request.status == "pending"
    assert rows(db, world["owner"].email, channel="email") == []


@pytest.mark.parametrize("data", ["join:ok:999999:1", "join:ok:x:y", "join:maybe:1", "other"])
def test_odd_button_data_is_ignored(client, db, world, data):
    ask(client)
    hook(client, press(data))
    assert db.query(TelegramJoinRequest).one().status == "pending"


def test_a_confirmed_salon_must_exist(client, db, world):
    ask(client)
    request = db.query(TelegramJoinRequest).one()
    hook(client, press(f"join:ok:{request.id}:999999"))
    db.refresh(request)
    assert request.status == "pending"


def test_a_bad_email_is_asked_again(client, db, world):
    for text in ("/join", "Eva", "Lotos", "not an email"):
        hook(client, message(text))
    assert db.query(TelegramJoinRequest).one().status == "email"
    hook(client, message("eva@example.com"))
    assert db.query(TelegramJoinRequest).one().status == "pending"


def test_one_open_request_per_chat_and_cancel(client, db, world):
    ask(client)
    hook(client, message("/join"))
    assert db.query(TelegramJoinRequest).count() == 1

    hook(client, message("/cancel"))
    assert db.query(TelegramJoinRequest).one().status == "cancelled"
    # the admin's buttons on a cancelled request do nothing
    request = db.query(TelegramJoinRequest).one()
    hook(client, press(f"join:ok:{request.id}:{world['salon'].id}"))
    assert rows(db, world["owner"].email, channel="email") == []


def test_three_requests_a_day_per_chat(client, db, world):
    for _ in range(3):
        ask(client)
        hook(client, message("/cancel"))
    alerts_before = len(rows(db, ADMIN_CHAT))
    ask(client)
    assert db.query(TelegramJoinRequest).count() == 3
    assert len(rows(db, ADMIN_CHAT)) == alerts_before


def test_a_linked_chat_does_not_file_requests(client, db, world):
    link(db, world["owner"], OWNER_CHAT)
    ask(client, chat_id=OWNER_CHAT)
    assert db.query(TelegramJoinRequest).count() == 0


def test_the_stranger_reply_mentions_join(client, db, world):
    hook(client, message("hello"))
    assert "/join" in texts(db, ASKER)[-1]


def test_long_answers_are_cut(client, db, world):
    ask(client, name="E" * 500, salon="L" * 500)
    request = db.query(TelegramJoinRequest).one()
    assert len(request.full_name) <= 120 and len(request.salon_name) <= 120


class _Response:
    status_code = 200

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


def test_the_transport_sends_buttons(monkeypatch):
    calls = []
    monkeypatch.setattr(requests, "post", lambda url, json, timeout: calls.append(json) or _Response())
    notification_transport.TelegramBotTransport().send(OutboundMessage(
        channel="telegram", recipient=str(ASKER), text="Request",
        data={"buttons": [[{"text": "Yes", "data": "join:ok:1:2"}]]}))
    assert calls[0]["reply_markup"] == {"inline_keyboard": [[{"text": "Yes", "callback_data": "join:ok:1:2"}]]}


def test_the_worker_hands_buttons_to_the_transport(client, db, world):
    ask(client)
    rendered = notification_templates.render_outbox_notification(db, rows(db, ADMIN_CHAT)[-1])
    assert rendered.data and rendered.data["buttons"]
