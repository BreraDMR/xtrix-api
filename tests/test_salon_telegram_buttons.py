"""Buttons under the reminder in the salon's bot (C2, third slice).

"Confirm" marks the visit confirmed right from the chat, the way the booking page does; only the
client's own linked chat can press it for their own visit. "Manage booking" opens the booking page.
"""
from datetime import timedelta

from app.api.core.clock import utcnow
from app.db.models.visit import Visit
from tests.test_salon_telegram_messages import (  # noqa: F401 - fixtures
    _bot, _client, _deliver, _ok, _rows, _sent_to_bot, _visit, live, salon,
)
from app.api.core import notification_templates, notification_worker


def _secret(calls):
    return [body for url, body in calls if url.endswith("/setWebhook")][-1]["secret_token"]


def _press(client, account_id, secret, data, chat_id=555, update_id=900):
    return client.post(f"/public/telegram/salons/{account_id}/webhook",
                       headers={"X-Telegram-Bot-Api-Secret-Token": secret},
                       json={"update_id": update_id, "callback_query": {
                           "id": "cbq1", "data": data, "from": {"id": chat_id, "language_code": "en"},
                           "message": {"message_id": 7, "chat": {"id": chat_id, "type": "private"}}}})


def _deliver_reminder(db, visit_id):
    row = [r for r in _rows(db, visit_id) if r.channel == "telegram" and r.kind == "booking_reminder"][0]
    notification_worker.run_once(db, lambda r: notification_templates.send_outbox_message(db, r),
                                 now=row.scheduled_at + timedelta(minutes=1))


def test_the_reminder_has_confirm_and_manage_buttons(client, db, live, salon):  # noqa: F811
    _bot(client, salon)
    visit = _visit(client, salon, _client(client, db, salon))
    _deliver_reminder(db, visit["id"])
    reminder = [m for m in _sent_to_bot(live, "123:salon-token") if "reply_markup" in m][0]
    buttons = [b for line in reminder["reply_markup"]["inline_keyboard"] for b in line]
    assert buttons[0]["callback_data"] == f"confirm:{visit['id']}"
    assert "/manage#token=" in buttons[1]["url"]


def test_the_client_confirms_from_the_chat(client, db, live, salon):  # noqa: F811
    account_id = _bot(client, salon)
    visit = _visit(client, salon, _client(client, db, salon))
    answer = _ok(_press(client, account_id, _secret(live), f"confirm:{visit['id']}"))
    assert answer["method"] == "answerCallbackQuery" and answer["callback_query_id"] == "cbq1"
    db.expire_all()
    assert db.get(Visit, visit["id"]).client_confirmed_at is not None
    # Telegram resending the same press changes nothing and asks nothing
    assert _ok(_press(client, account_id, _secret(live), f"confirm:{visit['id']}")) == {"ok": True}


def test_another_chat_can_not_confirm_someone_elses_visit(client, db, live, salon):  # noqa: F811
    account_id = _bot(client, salon)
    visit = _visit(client, salon, _client(client, db, salon))
    _client(client, db, salon, email="petra@seznam.cz", chat_id=777)
    answer = _ok(_press(client, account_id, _secret(live), f"confirm:{visit['id']}", chat_id=777))
    assert answer["method"] == "answerCallbackQuery"
    db.expire_all()
    assert db.get(Visit, visit["id"]).client_confirmed_at is None


def test_a_started_visit_is_not_confirmed(client, db, live, salon):  # noqa: F811
    account_id = _bot(client, salon)
    visit = _visit(client, salon, _client(client, db, salon))
    row = db.get(Visit, visit["id"])
    row.date_start = utcnow() - timedelta(minutes=5)
    db.commit()
    _ok(_press(client, account_id, _secret(live), f"confirm:{visit['id']}"))
    db.expire_all()
    assert db.get(Visit, visit["id"]).client_confirmed_at is None


def test_the_bot_listens_to_button_presses(client, db, live, salon):  # noqa: F811
    _bot(client, salon)
    hook = [body for url, body in live if url.endswith("/setWebhook")][-1]
    assert hook["allowed_updates"][:2] == ["message", "callback_query"]  # C11 adds the Telegram Business updates
