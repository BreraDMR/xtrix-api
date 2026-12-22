"""The owner hears about failed deliveries right away (W13), not only in the morning digest.

Two signals from the outbox: the last few messages of a channel all failed, or the provider refused
the salon's key. One alert per salon, channel and reason a day (sent log); by the Xtrix bot when the
owner linked a chat, otherwise by e-mail.
"""
import pytest

from app.api.core import delivery_alerts, notify
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.telegram_link import TelegramLink


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "_send_email", lambda to, subject, body: sent.append((to, subject, body)) or True)
    return sent


@pytest.fixture
def salon(client, make_user, headers_for):
    owner = make_user("business_owner")
    r = client.post("/businesses/", json={"name": "Lotos", "business_type": "salon"}, headers=headers_for(owner))
    assert r.status_code in (200, 201), r.text
    return owner, r.json()["id"]


def _row(db, business_id, n, channel="sms", status="failed", error="bulkgate_http:500", delivery=None, attempts=5):
    db.add(NotificationOutbox(business_id=business_id, event_key=f"w13:{business_id}:{channel}:{n}", kind="booking_reminder",
                              channel=channel, recipient=f"+42077700{n:04d}", payload={}, status=status, attempts=attempts,
                              last_error=error, delivery_status=delivery))
    db.commit()


def _to(mails, owner):
    return [m for m in mails if m[0] == owner.email]


def test_five_failed_messages_in_a_row_reach_the_owner_once(db, salon, mails):
    owner, business_id = salon
    for n in range(5):
        _row(db, business_id, n)
    delivery_alerts.run(db)
    [(_, subject, body)] = _to(mails, owner)
    assert "SMS" in subject and "Lotos" in body
    # the next round, the same trouble: no second alert today
    _row(db, business_id, 5)
    delivery_alerts.run(db)
    assert len(_to(mails, owner)) == 1


def test_one_delivered_message_breaks_the_run(db, salon, mails):
    owner, business_id = salon
    for n in range(4):
        _row(db, business_id, n)
    _row(db, business_id, 4, status="sent", error=None, delivery="delivered")
    delivery_alerts.run(db)
    assert _to(mails, owner) == []


def test_a_message_the_operator_lost_counts_as_failed(db, salon, mails):
    owner, business_id = salon
    for n in range(5):
        _row(db, business_id, n, channel="whatsapp", status="sent", error=None, delivery="undelivered")
    delivery_alerts.run(db)
    [(_, subject, _)] = _to(mails, owner)
    assert "WhatsApp" in subject


def test_a_refused_key_is_told_at_the_first_attempt(db, salon, mails):
    owner, business_id = salon
    # still waiting for a retry, but a 401 never gets better by retrying
    _row(db, business_id, 0, channel="whatsapp", status="pending", error="twilio_http:401", attempts=1)
    delivery_alerts.run(db)
    [(_, subject, body)] = _to(mails, owner)
    assert "WhatsApp" in subject and "Lotos" in body


def test_our_own_settings_and_test_contacts_are_not_a_failure(db, salon, mails):
    owner, business_id = salon
    for n in range(5):
        _row(db, business_id, n, error="pilot_delivery_disabled")
    delivery_alerts.run(db)
    assert _to(mails, owner) == []


def test_another_salons_trouble_is_not_ours(db, client, make_user, headers_for, salon, mails):
    owner, _ = salon
    other = make_user("business_owner")
    theirs = client.post("/businesses/", json={"name": "Jiny", "business_type": "salon"}, headers=headers_for(other)).json()["id"]
    for n in range(5):
        _row(db, theirs, n)
    delivery_alerts.run(db)
    assert _to(mails, owner) == []
    assert len(_to(mails, other)) == 1


def test_a_linked_owner_gets_it_in_the_xtrix_bot(db, salon, mails):
    owner, business_id = salon
    db.add(TelegramLink(user_id=owner.id, chat_id=913000 + owner.id, language="en"))
    db.commit()
    _row(db, business_id, 0, channel="telegram", status="pending", error="telegram_http:401", attempts=1)
    delivery_alerts.run(db)
    assert _to(mails, owner) == []
    queued = db.query(NotificationOutbox).filter(NotificationOutbox.business_id.is_(None),
                                                 NotificationOutbox.recipient == str(913000 + owner.id)).all()
    assert len(queued) == 1 and "Telegram" in queued[0].payload["text"]
