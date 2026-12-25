"""C5: what a client writes about their health goes into their notes, by the AI (Damir, 06.12).

The AI reads the client's new messages once, writes the health facts it finds as one note on the client's card
(no author - it is the AI's) and never reads the same message twice. The medical card itself stays for people
to fill. Leads without a card and salons without the AI administrator get nothing.
"""
import pytest

from app.ai import chat_admin
from app.ai.errors import AIBusy
from app.api.core import inbox
from app.db.models.client_note import ClientNote
from app.db.models.conversation import Conversation
from app.db.models.user import User
from app.db.models.user_preferences import UserPreferences
from tests.test_ai_admin import _switch_on, sent  # noqa: F401 - fixture
from tests.test_ai_admin_pool import FakePool

pytest_plugins = ["tests.test_multi_service"]

REPLY = {"action": "reply", "text": "Kolega se vám ozve."}


@pytest.fixture
def pool(monkeypatch):
    def use(*steps):
        fake = FakePool(*steps)
        monkeypatch.setattr(chat_admin, "client_factory", lambda: None)
        monkeypatch.setattr(chat_admin, "pool_factory", lambda: fake)
        return fake
    return use


def _say(db, salon, words, client_id="card"):
    db.expire_all()
    client_id = salon["client"]["id"] if client_id == "card" else client_id
    message = inbox.record_inbound(db, salon["business"]["id"], "telegram", "555", words, title="Jana",
                                   client_id=client_id)
    db.commit()
    return db.get(Conversation, message.conversation_id)


def _notes(db, salon):
    db.expire_all()
    return [note.body for note in db.query(ClientNote).filter_by(client_id=salon["client"]["id"]).order_by(ClientNote.id)]


def test_health_facts_from_messages_become_one_note(client, db, salon, make_user, headers_for, pool, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for)
    _say(db, salon, "Dobrý den, jsem ve 4. měsíci těhotenství a mám alergii na latex.")
    fake = pool(REPLY, {"facts": ["Těhotná (4. měsíc)", "Alergie na latex"]})
    chat_admin.run_pending(db)
    [note] = _notes(db, salon)
    assert "Těhotná (4. měsíc)" in note and "Alergie na latex" in note
    assert db.query(ClientNote).filter_by(client_id=salon["client"]["id"]).one().author_id is None
    # the health read gets only the client's words, as data
    system, *rest = fake.requests[-1].messages
    assert "health" in system.content and "latex" in rest[-1].content


def test_the_note_is_in_the_salon_language_with_the_client_words_below(client, db, salon, make_user, headers_for, pool, sent):  # noqa: F811
    # a Czech master must be able to read an allergy a client wrote in Vietnamese (XT-1191)
    _switch_on(client, db, salon, make_user, headers_for)
    owner = db.query(User).filter_by(email="multi.owner@example.com").one()
    prefs = db.query(UserPreferences).filter_by(user_id=owner.id).first() or UserPreferences(user_id=owner.id)
    prefs.language = "cs"
    db.add(prefs)
    db.commit()
    _say(db, salon, "Tôi bị dị ứng với latex và đang mang thai.")
    fake = pool(REPLY, {"facts": [{"fact": "Alergie na latex", "original": "Dị ứng với latex"},
                                  {"fact": "Těhotná", "original": "Těhotná"}]})
    chat_admin.run_pending(db)
    [note] = _notes(db, salon)
    assert note.splitlines() == ["• Alergie na latex", "  Dị ứng với latex", "• Těhotná"]
    assert "Czech" in fake.requests[-1].messages[0].content


def test_each_message_is_read_once_and_nothing_found_writes_nothing(client, db, salon, make_user, headers_for, pool, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for)
    _say(db, salon, "Mám alergii na latex.")
    pool(REPLY, {"facts": ["Alergie na latex"]})
    chat_admin.run_pending(db)
    _say(db, salon, "Můžu přijít v pátek?")
    fake = pool(REPLY, {"facts": []})
    chat_admin.run_pending(db)
    assert len(_notes(db, salon)) == 1
    assert "latex" not in fake.requests[-1].messages[-1].content     # the old message is not read again


def test_a_busy_pool_leaves_the_messages_for_later(client, db, salon, make_user, headers_for, pool, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for)
    _say(db, salon, "Beru isotretinoin.")
    pool(REPLY, AIBusy("rest"))
    chat_admin.run_pending(db)
    assert _notes(db, salon) == []
    _say(db, salon, "Platí ten pátek?")
    fake = pool(REPLY, {"facts": ["Užívá isotretinoin"]})
    chat_admin.run_pending(db)
    assert "isotretinoin" in fake.requests[-1].messages[-1].content and len(_notes(db, salon)) == 1


def test_leads_and_salons_without_the_ai_get_nothing(client, db, salon, make_user, headers_for, pool, sent):  # noqa: F811
    _say(db, salon, "Mám alergii na latex.")              # the AI administrator is off
    fake = pool()
    chat_admin.run_pending(db)
    assert fake.requests == [] and _notes(db, salon) == []
    _switch_on(client, db, salon, make_user, headers_for)
    inbox.record_inbound(db, salon["business"]["id"], "telegram", "777", "Mám alergii na latex.", title="Lead")
    db.commit()
    fake = pool(REPLY)
    chat_admin.run_pending(db)
    assert len(fake.requests) == 1 and _notes(db, salon) == []     # only the answer, no health read for a lead
