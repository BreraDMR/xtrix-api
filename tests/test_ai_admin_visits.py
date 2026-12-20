"""C10, third slice (decision 07.12): moving and cancelling from the chat go through the booking's manage link, where
every rule of the salon applies. The AI lists the upcoming visits of the conversation's client - only a client known
for sure (the channel's own phone, a linked Telegram, a staff link) - each with a fresh manage link."""
from datetime import timedelta

from app.ai import chat_admin
from app.api.core import inbox
from app.api.core.clock import utcnow
from app.db.models.booking_manage_token import BookingManageToken
from app.db.models.conversation import Conversation
from app.db.models.visit import Visit
from tests.test_ai_admin import _switch_on, claude, sent, text, tool  # noqa: F401 - fixtures
from tests.test_multi_service import _ok

pytest_plugins = ["tests.test_multi_service"]


def _visit(client, salon, hours, **extra):
    return _ok(client.post("/visits/", headers=salon["headers"], json={
        "client_id": salon["client"]["id"], "specialist_id": salon["owner"].id, "service_id": salon["first"]["id"],
        "date_start": (salon["start"] + timedelta(hours=hours)).isoformat(), **extra}), "visit")


def _conversation(db, salon, client_id):
    db.expire_all()
    message = inbox.record_inbound(db, salon["business"]["id"], "whatsapp", "+420700555111", "Můžu přesunout termín?",
                                   title="Multi Client", client_id=client_id)
    db.commit()
    return db.get(Conversation, message.conversation_id)


def _result(fake):
    return fake.requests[1]["messages"][-1]["content"][0]


def test_the_clients_upcoming_visits_come_with_manage_links(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for)
    coming = _visit(client, salon, 2)
    gone = _visit(client, salon, 3)
    _ok(client.put(f"/visits/{gone['id']}", headers=salon["headers"], json={"status": "cancelled"}), "cancel")
    _conversation(db, salon, salon["client"]["id"])
    fake = claude([tool("my_visits", {})], [text("Tady je odkaz pro přesun.")])
    chat_admin.run_pending(db)
    result = _result(fake)
    assert not result.get("is_error")
    assert f"#{coming['id']}" in result["content"] and f"#{gone['id']}" not in result["content"]
    assert "/manage#token=" in result["content"]
    assert db.query(BookingManageToken).filter(BookingManageToken.visit_id == coming["id"]).count() == 1


def test_a_past_visit_or_another_clients_is_not_listed(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for)
    past = _visit(client, salon, 1)
    db.get(Visit, past["id"]).date_start = utcnow() - timedelta(days=2)
    db.commit()
    other = _ok(client.post("/clients/", headers=salon["headers"], json={"full_name": "Someone Else",
                                                                        "contact_phone": "+420700999888"}), "other")
    theirs = _ok(client.post("/visits/", headers=salon["headers"], json={
        "client_id": other["id"], "specialist_id": salon["owner"].id, "service_id": salon["first"]["id"],
        "date_start": (salon["start"] + timedelta(hours=4)).isoformat()}), "their visit")
    _conversation(db, salon, salon["client"]["id"])
    fake = claude([tool("my_visits", {})], [text("Nemáte žádný budoucí termín.")])
    chat_admin.run_pending(db)
    content = _result(fake)["content"]
    assert f"#{past['id']}" not in content and f"#{theirs['id']}" not in content


def test_an_unknown_writer_gets_no_visits(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for)
    _visit(client, salon, 2)
    _conversation(db, salon, None)
    fake = claude([tool("my_visits", {})], [text("Kolega se vám ozve.")])
    chat_admin.run_pending(db)
    result = _result(fake)
    assert result["is_error"] is True and "/manage" not in result["content"]
    assert db.query(BookingManageToken).count() == 0


def test_both_modes_offer_the_visits(client, db, salon, make_user, headers_for, claude, sent):  # noqa: F811
    _switch_on(client, db, salon, make_user, headers_for)
    _conversation(db, salon, salon["client"]["id"])
    fake = claude([text("Dobrý den")])
    chat_admin.run_pending(db)
    assert "my_visits" in {t["name"] for t in fake.requests[0]["tools"]}
    assert "manage" in fake.requests[0]["system"].lower() or "link" in fake.requests[0]["system"].lower()
