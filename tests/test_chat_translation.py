"""Translated inbox (R14, J8): the master writes in their language, the client reads in theirs.

The salon turns translation on (off by default) and each person picks the language they read and
write chats in - Vietnamese too. A client's message keeps its original and gets a translation for
the reader; an answer is translated before it leaves, only the translation reaches the client and
the original stays with the message. Numbers, times, prices, links and e-mails of the translation are
checked against the original: a translation that lost or changed one is not sent unless the person
saw the difference and sends it anyway. Models are the free pool behind app.ai.router.
"""
import pytest

from app.ai.errors import AIUnavailable
from app.ai.router import GenerateResult
from app.api.core.chat_translation import fact_mismatches
from app.db.models.conversation import ConversationMessage
from tests.test_inbox import _secret, _write
from tests.test_salon_telegram_messages import (  # noqa: F401 - fixtures
    _bot, _client, _ok, _sent_to_bot, live, salon,
)


class FakeRouter:
    """Answers from a table: (text, target language) -> (translation, source language)."""

    def __init__(self, table):
        self.table, self.calls = table, []
        self.slots = [object()]

    def generate(self, messages, schema, role="fast"):
        target = messages[0].content.split("into language: ")[1].split("\n")[0].strip()
        text = messages[-1].content
        self.calls.append((text, target))
        if (text, target) not in self.table:
            raise AIUnavailable("no slot gave a valid answer")
        translation, source = self.table[(text, target)]
        return GenerateResult(schema(translation=translation, source_language=source), 1, "fake", "fake", 0, 0, 0.0, 1)


@pytest.fixture
def models(monkeypatch):
    router = FakeRouter({
        ("Chào chị, 10:30 được không?", "en"): ("Hi, is 10:30 ok?", "vi"),
        ("Yes, 10:30 is fine, it costs 450 CZK.", "vi"): ("Vâng, 10:30 được, giá 450 CZK.", "en"),
        ("See you at 14:00 for 900 CZK.", "vi"): ("Hẹn gặp lúc 15:00, giá 900 CZK.", "en"),
    })
    monkeypatch.setattr("app.api.core.chat_translation.get_router", lambda: router)
    return router


def _conversation(client, live, salon, text):  # noqa: F811
    account_id = _bot(client, salon)
    _write(client, account_id, _secret(live), text)
    return _ok(client.get("/inbox/conversations", headers=salon["headers"]))[0]


def _turn_on(client, salon, language="en"):  # noqa: F811
    return client.put("/inbox/translation-settings", headers=salon["headers"],
                      json={"enabled": True, "language": language})


def test_translation_is_off_until_the_salon_turns_it_on(client, db, live, salon, models):  # noqa: F811
    settings = _ok(client.get("/inbox/translation-settings", headers=salon["headers"]))
    assert settings["enabled"] is False and settings["language"] is None
    assert "vi" in settings["languages"]
    item = _conversation(client, live, salon, "Chào chị, 10:30 được không?")
    message = _ok(client.get(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"]))[0]
    response = client.post(f"/inbox/conversations/{item['id']}/messages/{message['id']}/translate",
                           headers=salon["headers"])
    assert response.status_code == 409
    assert models.calls == []
    assert client.put("/inbox/translation-settings", headers=salon["headers"],
                      json={"enabled": True, "language": "xx"}).status_code == 422


def test_the_clients_message_keeps_its_original_and_gets_a_translation(client, db, live, salon, models):  # noqa: F811
    assert _turn_on(client, salon).status_code == 200
    item = _conversation(client, live, salon, "Chào chị, 10:30 được không?")
    message = _ok(client.get(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"]))[0]

    out = _ok(client.post(f"/inbox/conversations/{item['id']}/messages/{message['id']}/translate",
                          headers=salon["headers"]))
    assert out["text"] == "Chào chị, 10:30 được không?"
    assert out["translation"] == "Hi, is 10:30 ok?" and out["translation_language"] == "en"
    # asked again - kept, the models are not asked twice
    _ok(client.post(f"/inbox/conversations/{item['id']}/messages/{message['id']}/translate", headers=salon["headers"]))
    assert len(models.calls) == 1
    feed = _ok(client.get("/inbox/conversations", headers=salon["headers"]))[0]
    assert feed["client_language"] == "vi"
    listed = _ok(client.get(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"]))[0]
    assert listed["translation"] == "Hi, is 10:30 ok?"


def test_the_answer_reaches_the_client_translated_and_the_original_stays(client, db, live, salon, models):  # noqa: F811
    _turn_on(client, salon)
    item = _conversation(client, live, salon, "Chào chị, 10:30 được không?")
    first = _ok(client.get(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"]))[0]
    _ok(client.post(f"/inbox/conversations/{item['id']}/messages/{first['id']}/translate", headers=salon["headers"]))

    preview = _ok(client.post(f"/inbox/conversations/{item['id']}/translation-preview", headers=salon["headers"],
                              json={"text": "Yes, 10:30 is fine, it costs 450 CZK."}))
    assert preview == {"translation": "Vâng, 10:30 được, giá 450 CZK.", "language": "vi", "mismatches": []}

    sent = _ok(client.post(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"], json={
        "text": "Yes, 10:30 is fine, it costs 450 CZK.", "translation": preview["translation"]}))
    assert sent["text"] == "Vâng, 10:30 được, giá 450 CZK."
    assert sent["original_text"] == "Yes, 10:30 is fine, it costs 450 CZK."
    assert _sent_to_bot(live, "123:salon-token")[-1]["text"] == "Vâng, 10:30 được, giá 450 CZK."
    row = db.get(ConversationMessage, sent["id"])
    assert row.original_language == "en" and row.translation_language == "vi"


def test_a_translation_that_changed_the_time_is_not_sent_unknowingly(client, db, live, salon, models):  # noqa: F811
    _turn_on(client, salon)
    item = _conversation(client, live, salon, "Chào chị, 10:30 được không?")
    first = _ok(client.get(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"]))[0]
    _ok(client.post(f"/inbox/conversations/{item['id']}/messages/{first['id']}/translate", headers=salon["headers"]))
    original = "See you at 14:00 for 900 CZK."

    preview = _ok(client.post(f"/inbox/conversations/{item['id']}/translation-preview", headers=salon["headers"],
                              json={"text": original}))
    assert preview["mismatches"] == ["14:00"]
    before = len(_sent_to_bot(live, "123:salon-token"))
    refused = client.post(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"],
                          json={"text": original, "translation": preview["translation"]})
    assert refused.status_code == 409
    assert refused.json()["error"]["detail"]["code"] == "translation_mismatch"
    assert len(_sent_to_bot(live, "123:salon-token")) == before
    sent = _ok(client.post(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"], json={
        "text": original, "translation": preview["translation"], "accept_mismatches": True}))
    assert sent["text"] == preview["translation"]


def test_no_model_answers_and_nothing_breaks(client, db, live, salon, models):  # noqa: F811
    _turn_on(client, salon)
    item = _conversation(client, live, salon, "Something the table does not know")
    message = _ok(client.get(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"]))[0]
    response = client.post(f"/inbox/conversations/{item['id']}/messages/{message['id']}/translate",
                           headers=salon["headers"])
    assert response.status_code == 503
    # a plain answer still goes out untouched
    plain = _ok(client.post(f"/inbox/conversations/{item['id']}/messages", headers=salon["headers"],
                            json={"text": "Hello"}))
    assert plain["text"] == "Hello" and plain["original_text"] is None


def test_facts_are_compared_regardless_of_local_number_formats():
    assert fact_mismatches("Price 1 500 Kč at 9:00", "Cena 1.500 Kč v 09:00") == []
    assert fact_mismatches("12,50 € tomorrow", "12.50 € morgen") == []
    assert fact_mismatches("Come at 10", "Přijďte v deset") == ["10"]
    assert fact_mismatches("Write to a@b.cz", "Napište na a@b.com") == ["a@b.cz"]
    assert fact_mismatches("Address: Dlouhá 12, 110 00 Praha", "Adresa: Dlouhá 21, 110 00 Praha") == ["12"]
