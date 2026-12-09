"""C10, second slice: the AI administrator books from the chat (decision 07.12). Only in "auto" mode, only after
the client's explicit yes to one question naming service, master, day and time and the salon keeping their name and
phone - the tool takes that yes as client_confirmed. The booking follows the online booking's rules (free time,
horizon, the client found or made by phone); a WhatsApp or SMS chat gives the phone itself."""
from app.ai import chat_admin
from app.api.core import inbox
from app.db.models.client import Client
from app.db.models.conversation import Conversation
from app.db.models.visit import Visit
from tests.test_ai_admin import FakeClaude, _switch_on, claude, sent, text, tool  # noqa: F401 - fixtures
from tests.test_multi_service import _ok

pytest_plugins = ["tests.test_multi_service"]

PHONE = "+420777555444"


def _chat(db, salon, channel="whatsapp", chat_id=PHONE):
    db.expire_all()
    message = inbox.record_inbound(db, salon["business"]["id"], channel, chat_id, "Ano, objednejte mě", title="Jana")
    db.commit()
    return db.get(Conversation, message.conversation_id)


def _book(salon, hour="10:00", confirmed=True, **extra):
    return tool("book", {"service_id": salon["first"]["id"], "start": f"{salon['local_day'].isoformat()}T{hour}",
                         "staff_id": None, "full_name": "Jana Nováková", "phone": "", "client_confirmed": confirmed,
                         **extra})


def _visits(db, salon):
    return db.query(Visit).filter(Visit.business_id == salon["business"]["id"], Visit.deleted_at.is_(None)).all()


def test_a_confirmed_booking_is_made_by_the_online_rules(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for, mode="auto")
    conversation = _chat(db, salon)
    fake = claude([_book(salon)], [text("Hotovo, čekáme vás.")])
    chat_admin.run_pending(db)
    [visit] = _visits(db, salon)
    db.refresh(conversation)
    person = db.get(Client, visit.client_id)
    assert person.contact_phone == PHONE and person.full_name == "Jana Nováková"
    assert conversation.client_id == person.id
    result = fake.requests[1]["messages"][-1]["content"][0]
    assert not result.get("is_error") and f"#{visit.id}" in result["content"]
    assert sent == [(conversation.id, "Hotovo, čekáme vás.")]


def test_without_the_clients_yes_nothing_is_booked(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for, mode="auto")
    _chat(db, salon)
    fake = claude([_book(salon, confirmed=False)], [text("Mám vás objednat na 10:00?")])
    chat_admin.run_pending(db)
    assert _visits(db, salon) == []
    assert fake.requests[1]["messages"][-1]["content"][0]["is_error"] is True


def test_suggest_mode_never_books(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for, mode="suggest")
    _chat(db, salon)
    fake = claude([text("Návrh")])
    chat_admin.run_pending(db)
    assert "book" not in {t["name"] for t in fake.requests[0]["tools"]}


def test_auto_mode_offers_booking(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for, mode="auto")
    _chat(db, salon)
    fake = claude([text("Dobrý den")])
    chat_admin.run_pending(db)
    tools = {t["name"]: t for t in fake.requests[0]["tools"]}
    assert "book" in tools and tools["book"]["strict"] is True
    assert "yes" in fake.requests[0]["system"].lower()


def test_a_telegram_chat_needs_a_phone(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for, mode="auto")
    _chat(db, salon, channel="telegram", chat_id="555")
    second = _book(salon, phone="+420777666777")
    second.id = "toolu_2"
    fake = claude([_book(salon)], [second], [text("Hotovo")])
    chat_admin.run_pending(db)
    results = [block for turn in fake.requests[-1]["messages"] if isinstance(turn["content"], list)
               for block in turn["content"] if isinstance(block, dict) and block.get("type") == "tool_result"]
    first = next(block for block in results if block["tool_use_id"] == "toolu_1")
    assert first["is_error"] is True and "phone" in first["content"]
    [visit] = _visits(db, salon)
    assert db.get(Client, visit.client_id).contact_phone == "+420777666777"
    # a phone typed in a chat proves nothing: the conversation is not tied to that client's card
    conversation = db.query(Conversation).filter_by(channel="telegram").one()
    assert conversation.client_id is None


def test_a_taken_time_is_refused_without_breaking_the_round(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for, mode="auto")
    _chat(db, salon)
    claude([_book(salon)], [text("Hotovo")])
    chat_admin.run_pending(db)
    _chat(db, salon, chat_id="+420777000999")
    fake = claude([_book(salon)], [text("Ten čas je už obsazený, nabídnu jiný.")])
    assert chat_admin.run_pending(db) == {"answered": 1}
    refused = fake.requests[1]["messages"][-1]["content"][0]
    assert refused["is_error"] is True and "free" in refused["content"]
    assert len(_visits(db, salon)) == 1


def test_a_time_outside_the_schedule_is_refused(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for, mode="auto")
    _chat(db, salon)
    fake = claude([_book(salon, hour="22:00")], [text("V tu dobu nepracujeme.")])
    chat_admin.run_pending(db)
    assert _visits(db, salon) == []
    assert fake.requests[1]["messages"][-1]["content"][0]["is_error"] is True
