"""Telegram from the salon's own account (C11, decision 23.12) through Telegram Business.

The owner connects the salon's bot (C2) to their own Telegram account (Telegram Business, Premium). Telegram then
sends the bot `business_connection` and `business_message` updates, and the bot may answer for the account within
24 hours of the client's last message. Anyone with Premium could connect the salon's bot to their own account, so
a new connection waits until the owner accepts it in Xtrix; until then nothing it brings is kept. These are the
owner's personal chats: the AI administrator never takes them. Telegram is never called for real here.
"""
from datetime import timedelta

import pytest
import requests

from app.db.models.business_feature import BusinessFeature
from app.db.models.conversation import Conversation, ConversationMessage
from tests.test_salon_telegram_bot import _ok, _verified_bot, salon, telegram  # noqa: F401

OWNER_TG = 777000111
CLIENT_TG = 555000222


@pytest.fixture(autouse=True)
def sent_message_ids(telegram, monkeypatch):  # noqa: F811
    """Telegram answers sendMessage with the message it sent."""
    def post(url, json=None, timeout=None, **kwargs):
        response = telegram.post(url, json=json, timeout=timeout, **kwargs)
        if url.endswith("/sendMessage"):
            response.body = {"ok": True, "result": {"message_id": 42}}
        return response
    monkeypatch.setattr(requests, "post", post)


def _update(client, account_id, secret, update):
    r = client.post(f"/public/telegram/salons/{account_id}/webhook",
                    headers={"X-Telegram-Bot-Api-Secret-Token": secret}, json=update)
    assert r.status_code == 200, r.text
    return r


def _connection(update_id, connection_id="bc-1", user_id=OWNER_TG, enabled=True, can_reply=True):
    return {"update_id": update_id, "business_connection": {
        "id": connection_id, "user": {"id": user_id, "first_name": "Lenka", "username": "lenka_linie"},
        "user_chat_id": user_id, "date": 1766400000, "rights": {"can_reply": can_reply}, "is_enabled": enabled}}


def _message(update_id, text="Dobrý den, máte zítra volno?", sender=CLIENT_TG, connection_id="bc-1", chat=CLIENT_TG):
    return {"update_id": update_id, "business_message": {
        "message_id": update_id, "business_connection_id": connection_id, "date": 1766400000, "text": text,
        "chat": {"id": chat, "type": "private", "first_name": "Jana"},
        "from": {"id": sender, "first_name": "Jana", "last_name": "Nová"}}}


def _card(client, salon):  # noqa: F811
    return _ok(client.get("/channels/accounts", headers=salon["headers"]))["accounts"][0]


def _active(client, telegram, salon):  # noqa: F811
    account_id, secret = _verified_bot(client, salon, telegram)
    _update(client, account_id, secret, _connection(1))
    _ok(client.post(f"/channels/accounts/{account_id}/telegram-business/accept", headers=salon["headers"]))
    return account_id, secret


def test_the_bot_listens_for_business_updates(client, telegram, salon):  # noqa: F811
    _verified_bot(client, salon, telegram)
    hook = [call[2] for call in telegram.calls if call[1] == "setWebhook"][-1]
    assert {"message", "callback_query", "business_connection", "business_message"} <= set(hook["allowed_updates"])


def test_a_new_connection_waits_for_the_owner(client, db, telegram, salon):  # noqa: F811
    account_id, secret = _verified_bot(client, salon, telegram)
    _update(client, account_id, secret, _connection(1))
    business = _card(client, salon)["telegram_business"]
    assert business == {"status": "pending", "name": "Lenka", "username": "lenka_linie", "can_reply": True}
    _update(client, account_id, secret, _message(2))
    assert db.query(Conversation).count() == 0
    _ok(client.post(f"/channels/accounts/{account_id}/telegram-business/accept", headers=salon["headers"]))
    assert _card(client, salon)["telegram_business"]["status"] == "active"


def test_client_messages_land_in_the_inbox_and_the_owners_own_do_not(client, db, telegram, salon):  # noqa: F811
    account_id, secret = _active(client, telegram, salon)
    _update(client, account_id, secret, _message(2))
    _update(client, account_id, secret, _message(3, text="Ano, v 10:00", sender=OWNER_TG))
    _update(client, account_id, secret, _message(4, connection_id="bc-other"))
    conversation = db.query(Conversation).filter_by(business_id=salon["business_id"]).one()
    assert conversation.channel == "tg_business" and conversation.external_chat_id == str(CLIENT_TG)
    assert conversation.title == "Jana Nová"
    texts = [m.text for m in db.query(ConversationMessage).filter_by(conversation_id=conversation.id)]
    assert texts == ["Dobrý den, máte zítra volno?"]


def test_another_account_cannot_take_over_and_the_owner_can_disconnect(client, db, telegram, salon):  # noqa: F811
    account_id, secret = _active(client, telegram, salon)
    _update(client, account_id, secret, _connection(2, connection_id="bc-intruder", user_id=999))
    assert _card(client, salon)["telegram_business"]["username"] == "lenka_linie"
    assert _card(client, salon)["telegram_business"]["status"] == "active"
    r = client.delete(f"/channels/accounts/{account_id}/telegram-business", headers=salon["headers"])
    assert r.status_code == 204
    assert _card(client, salon)["telegram_business"] is None
    # switched off in Telegram: forgotten as well
    _update(client, account_id, secret, _connection(3))
    _ok(client.post(f"/channels/accounts/{account_id}/telegram-business/accept", headers=salon["headers"]))
    _update(client, account_id, secret, _connection(4, enabled=False))
    assert _card(client, salon)["telegram_business"] is None


def _conversation_id(client, salon):  # noqa: F811
    return _ok(client.get("/inbox/conversations", headers=salon["headers"]))[0]["id"]


def test_an_answer_goes_out_for_the_account_within_a_day(client, db, telegram, salon):  # noqa: F811
    account_id, secret = _active(client, telegram, salon)
    _update(client, account_id, secret, _message(2))
    telegram.calls.clear()
    answer = _ok(client.post(f"/inbox/conversations/{_conversation_id(client, salon)}/messages",
                             headers=salon["headers"], json={"text": "Ano, zítra v 10:00."}))
    assert answer["status"] == "sent", answer
    sent = [call[2] for call in telegram.calls if call[1] == "sendMessage"]
    assert sent == [{"business_connection_id": "bc-1", "chat_id": CLIENT_TG, "text": "Ano, zítra v 10:00."}]


def test_no_call_after_a_day_or_without_the_right_to_reply(client, db, telegram, salon):  # noqa: F811
    account_id, secret = _active(client, telegram, salon)
    _update(client, account_id, secret, _message(2))
    conversation_id = _conversation_id(client, salon)
    db.query(ConversationMessage).update({ConversationMessage.created_at: ConversationMessage.created_at - timedelta(hours=25)})
    db.commit()
    telegram.calls.clear()
    late = _ok(client.post(f"/inbox/conversations/{conversation_id}/messages", headers=salon["headers"], json={"text": "Pozdě"}))
    assert late["status"] == "skipped" and late["error"] == "tg_business_window_closed"
    _update(client, account_id, secret, _connection(3, can_reply=False))
    _update(client, account_id, secret, _message(4, text="Haló?"))
    muted = _ok(client.post(f"/inbox/conversations/{conversation_id}/messages", headers=salon["headers"], json={"text": "Ano"}))
    assert muted["status"] == "skipped" and muted["error"] == "salon_bot_unavailable"
    assert [call for call in telegram.calls if call[1] == "sendMessage"] == []


def test_the_ai_administrator_stays_out_of_personal_chats(client, db, telegram, salon):  # noqa: F811
    db.add(BusinessFeature(business_id=salon["business_id"], key="ai_admin", enabled=True))
    db.commit()
    account_id, secret = _active(client, telegram, salon)
    _update(client, account_id, secret, _message(2))
    conversation = db.query(Conversation).filter_by(business_id=salon["business_id"]).one()
    assert conversation.ai_pending_since is None
