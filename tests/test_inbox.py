"""The salon's inbox (C5, first slice): what clients write to the salon's bot, and answers from Xtrix.

A message from a linked chat lands in that client's conversation; an unknown chat becomes a lead
(a conversation without a client card). The owner reads the feed, opens a conversation (which marks
it read) and answers; the answer leaves through the salon's own bot only.
"""
from app.db.models.client_telegram_link import ClientTelegramLink
from tests.test_salon_telegram_messages import (  # noqa: F401 - fixtures
    _bot, _client, _ok, _sent_to_bot, live, salon,
)


def _secret(calls):
    return [body for url, body in calls if url.endswith("/setWebhook")][-1]["secret_token"]


def _write(client, account_id, secret, text, chat_id=555, update_id=1, name="Jana"):
    return client.post(f"/public/telegram/salons/{account_id}/webhook",
                       headers={"X-Telegram-Bot-Api-Secret-Token": secret},
                       json={"update_id": update_id, "message": {
                           "message_id": update_id, "text": text, "chat": {"id": chat_id, "type": "private"},
                           "from": {"id": chat_id, "first_name": name, "username": name.lower()}}})


def test_a_linked_clients_message_lands_in_their_conversation(client, db, live, salon):  # noqa: F811
    account_id = _bot(client, salon)
    client_id = _client(client, db, salon)
    assert _write(client, account_id, _secret(live), "Can I come at 10 instead?").status_code == 200

    feed = _ok(client.get("/inbox/conversations", headers=salon["headers"]))
    assert len(feed) == 1
    item = feed[0]
    assert item["client_id"] == client_id and item["client_name"] == "Jana Nova"
    assert item["channel"] == "telegram" and item["unread"] == 1
    assert item["last_text"] == "Can I come at 10 instead?"

    messages = _ok(client.get(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"]))
    assert [(m["direction"], m["text"]) for m in messages] == [("in", "Can I come at 10 instead?")]
    # opening it marks it read
    assert _ok(client.get("/inbox/conversations", headers=salon["headers"]))[0]["unread"] == 0


def test_an_unknown_chat_becomes_a_lead(client, db, live, salon):  # noqa: F811
    account_id = _bot(client, salon)
    _write(client, account_id, _secret(live), "Hi, do you do lashes?", chat_id=888, name="Olga")
    item = _ok(client.get("/inbox/conversations", headers=salon["headers"]))[0]
    assert item["client_id"] is None and item["title"] == "Olga"


def test_repeated_updates_and_commands_are_not_messages(client, db, live, salon):  # noqa: F811
    account_id = _bot(client, salon)
    secret = _secret(live)
    _write(client, account_id, secret, "Hello", update_id=5)
    _write(client, account_id, secret, "Hello", update_id=5)
    _write(client, account_id, secret, "/start", update_id=6)
    conversation = _ok(client.get("/inbox/conversations", headers=salon["headers"]))[0]
    messages = _ok(client.get(f"/inbox/conversations/{conversation['id']}/messages", headers=salon["headers"]))
    assert [m["text"] for m in messages] == ["Hello"]


def test_the_owner_answers_through_the_salons_bot(client, db, live, salon):  # noqa: F811
    account_id = _bot(client, salon)
    _client(client, db, salon)
    _write(client, account_id, _secret(live), "Is parking free?")
    conversation_id = _ok(client.get("/inbox/conversations", headers=salon["headers"]))[0]["id"]
    live.clear()
    answer = _ok(client.post(f"/inbox/conversations/{conversation_id}/messages", headers=salon["headers"],
                             json={"text": "Yes, right in front of the salon."}))
    assert answer["direction"] == "out" and answer["status"] == "sent"
    sent = _sent_to_bot(live, "123:salon-token")
    assert [(m["chat_id"], m["text"]) for m in sent] == [(555, "Yes, right in front of the salon.")]
    assert _sent_to_bot(live, "999:service-token") == []
    messages = _ok(client.get(f"/inbox/conversations/{conversation_id}/messages", headers=salon["headers"]))
    assert [m["direction"] for m in messages] == ["in", "out"]


def test_without_a_working_bot_the_answer_is_kept_as_failed(client, db, live, salon):  # noqa: F811
    account_id = _bot(client, salon)
    _write(client, account_id, _secret(live), "Hello?")
    conversation_id = _ok(client.get("/inbox/conversations", headers=salon["headers"]))[0]["id"]
    from app.db.models.business_channel_account import BusinessChannelAccount
    row = db.get(BusinessChannelAccount, account_id)
    row.status, row.webhook_secret_hash = "unverified", None
    db.commit()
    live.clear()
    answer = _ok(client.post(f"/inbox/conversations/{conversation_id}/messages", headers=salon["headers"],
                             json={"text": "Hi!"}))
    assert (answer["status"], answer["error"]) == ("skipped", "salon_bot_unavailable")
    assert _sent_to_bot(live, "999:service-token") == []


def test_another_salon_sees_nothing_and_can_not_answer(client, db, live, salon, make_user, headers_for):  # noqa: F811
    account_id = _bot(client, salon)
    _write(client, account_id, _secret(live), "Private question")
    conversation_id = _ok(client.get("/inbox/conversations", headers=salon["headers"]))[0]["id"]
    other = make_user("business_owner")
    oh = headers_for(other)
    client.post("/businesses/", json={"name": "Jiny", "business_type": "salon"}, headers=oh)
    assert _ok(client.get("/inbox/conversations", headers=oh)) == []
    assert client.get(f"/inbox/conversations/{conversation_id}/messages", headers=oh).status_code == 404
    live.clear()
    assert client.post(f"/inbox/conversations/{conversation_id}/messages", headers=oh,
                       json={"text": "x"}).status_code == 404
    assert live == []


def test_linking_later_attaches_the_lead_to_the_client(client, db, live, salon):  # noqa: F811
    account_id = _bot(client, salon)
    _write(client, account_id, _secret(live), "Hello", chat_id=999)
    client_id = _client(client, db, salon, chat_id=None)
    db.add(ClientTelegramLink(business_id=salon["business_id"], client_id=client_id, chat_id=999))
    db.commit()
    _write(client, account_id, _secret(live), "It's me again", chat_id=999, update_id=2)
    feed = _ok(client.get("/inbox/conversations", headers=salon["headers"]))
    assert len(feed) == 1 and feed[0]["client_id"] == client_id


def test_schema_names_stay_unique_in_the_contract():
    # two models with one name get module-path names in openapi, and the web types for both break
    import json
    spec = json.load(open("openapi.json"))
    assert not [name for name in spec["components"]["schemas"] if name.startswith("app__")]
