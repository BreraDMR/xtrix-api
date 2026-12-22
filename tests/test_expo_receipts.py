"""Expo push receipts (W19): a ticket only says Expo took the message; the receipt says what Apple or Google did.

About 15 minutes after sending (receipts live 24 hours) the job asks for them: ok marks the message delivered, an
error marks it undelivered, and DeviceNotRegistered forgets the phone, like a refused ticket already does.
"""
from datetime import timedelta

import pytest

from app.api.core import expo_receipts
from app.api.core.clock import utcnow
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visitor_push_token import VisitorPushToken
from tests.test_visitor_push import PHONE, TABLET, push, register, world  # noqa: F401 - fixtures


class FakeExpo:
    def __init__(self, receipts=None, status=200, fail=False):
        self.receipts, self.status, self.fail, self.asked = receipts or {}, status, fail, []

    def __call__(self, url, json=None, headers=None, timeout=None):
        assert url == expo_receipts.EXPO_RECEIPTS_URL
        if self.fail:
            raise OSError("Expo is down")
        self.asked.append(list(json["ids"]))
        receipts = self.receipts

        class Response:
            status_code = self.status

            @staticmethod
            def json():
                return {"data": {i: receipts[i] for i in json["ids"] if i in receipts}}
        return Response()


@pytest.fixture
def expo(monkeypatch):
    def use(**kwargs):
        fake = FakeExpo(**kwargs)
        monkeypatch.setattr(expo_receipts.requests, "post", fake)
        return fake
    return use


def _sent(db, push, ticket, token=PHONE, minutes_ago=20):  # noqa: F811
    row = NotificationOutbox(event_key=f"w19:{ticket}",
                             kind="booking_reminder_push", channel="push", recipient=token, payload={}, status="sent",
                             provider="expo", provider_message_id=ticket, sent_at=utcnow() - timedelta(minutes=minutes_ago))
    db.add(row)
    db.commit()
    return row


def test_an_ok_receipt_marks_the_reminder_delivered(db, client, push, expo):  # noqa: F811
    row = _sent(db, push, "ticket-ok")
    fake = expo(receipts={"ticket-ok": {"status": "ok"}})
    expo_receipts.run(db)
    db.refresh(row)
    assert ["ticket-ok"] in fake.asked
    assert row.delivery_status == "delivered" and row.delivered_at is not None


def test_a_phone_without_the_app_is_forgotten(db, client, push, expo):  # noqa: F811
    assert register(client, push["session_one"], PHONE).status_code == 204
    assert register(client, push["session_one"], TABLET).status_code == 204
    row = _sent(db, push, "ticket-gone")
    expo(receipts={"ticket-gone": {"status": "error", "message": "not registered",
                                   "details": {"error": "DeviceNotRegistered"}}})
    expo_receipts.run(db)
    db.refresh(row)
    assert row.delivery_status == "undelivered" and row.last_error == "expo_receipt:DeviceNotRegistered"
    tokens = {t for (t,) in db.query(VisitorPushToken.token).all()}
    assert PHONE not in tokens and TABLET in tokens


def test_another_error_keeps_the_phone(db, client, push, expo):  # noqa: F811
    assert register(client, push["session_one"], PHONE).status_code == 204
    row = _sent(db, push, "ticket-busy")
    expo(receipts={"ticket-busy": {"status": "error", "details": {"error": "MessageRateExceeded"}}})
    expo_receipts.run(db)
    db.refresh(row)
    assert row.delivery_status == "undelivered" and row.last_error == "expo_receipt:MessageRateExceeded"
    assert db.query(VisitorPushToken).filter(VisitorPushToken.token == PHONE).count() == 1


def test_only_receipts_that_can_exist_are_asked(db, push, expo):  # noqa: F811
    fresh = _sent(db, push, "ticket-fresh", minutes_ago=5)
    old = _sent(db, push, "ticket-old", minutes_ago=25 * 60)
    fake = expo(receipts={"ticket-fresh": {"status": "ok"}, "ticket-old": {"status": "ok"}})
    expo_receipts.run(db)
    asked = {ticket for batch in fake.asked for ticket in batch}
    assert "ticket-fresh" not in asked and "ticket-old" not in asked
    db.refresh(fresh)
    db.refresh(old)
    assert fresh.delivery_status is None and old.delivery_status is None


def test_a_receipt_not_ready_yet_is_asked_again(db, push, expo):  # noqa: F811
    row = _sent(db, push, "ticket-later")
    expo(receipts={})
    expo_receipts.run(db)
    db.refresh(row)
    assert row.delivery_status is None
    fake = expo(receipts={"ticket-later": {"status": "ok"}})
    expo_receipts.run(db)
    db.refresh(row)
    assert any("ticket-later" in batch for batch in fake.asked) and row.delivery_status == "delivered"


@pytest.mark.parametrize("trouble", [{"status": 500}, {"fail": True}])
def test_expo_trouble_changes_nothing(db, push, expo, trouble):  # noqa: F811
    row = _sent(db, push, f"ticket-{'http' if 'status' in trouble else 'down'}")
    expo(receipts={row.provider_message_id: {"status": "ok"}}, **trouble)
    expo_receipts.run(db)
    db.refresh(row)
    assert row.delivery_status is None
