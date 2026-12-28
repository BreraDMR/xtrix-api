"""SMS through the platform's account and the salon's prepaid parts (XT-1229).

A part is taken before the message leaves and given back when it did not leave or came back undelivered - each
exactly once, whatever repeats. BulkGate is a fake here. A salon with its own SMS account never touches its parts.
"""
# ruff: noqa: F811 - fixtures of the neighbours are imported by name
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
import requests
from pydantic import SecretStr
from sqlalchemy import text

from app.api.core import bulkgate_reports, channel_chain, delivery_alerts, notification_templates, notification_worker
from app.api.core import sms_balance
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.sms_balance import SmsBalance, SmsLedger
from app.db.session import SessionLocal
from tests.test_channel_chain import SMS, _account, _visit, live, salon  # noqa: F401 - fixtures


class Answer:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self.body = body or {"data": {"status": "accepted", "sms_id": "bg-1"}}

    def json(self):
        return self.body


@pytest.fixture
def platform(client, live, salon, monkeypatch):
    monkeypatch.setattr(settings, "bulkgate_application_id", "777")
    monkeypatch.setattr(settings, "bulkgate_application_token", SecretStr("platform-token"))
    monkeypatch.setattr(settings, "bulkgate_sender", "")
    box = {"answer": Answer(), "during": None}

    def post(url, json=None, **_kwargs):
        live.append((url, json))
        if box["during"]:
            box["during"]()
        if isinstance(box["answer"], Exception):
            raise box["answer"]
        return box["answer"]

    monkeypatch.setattr(requests, "post", post)
    r = client.put("/businesses/me/message-routes", json={"routes": {"booking_created": "sms", "booking_reminder": "off"}},
                   headers=salon["headers"])
    assert r.status_code == 200, r.text
    return box


def _give(db, salon, parts=10):
    sms_balance.top_up(db, salon["business_id"], "grant", parts, note="test")
    db.commit()


def _left(db, salon):
    db.expire_all()
    return sms_balance.parts_left(db, salon["business_id"])


def _ledger(db):
    db.expire_all()
    return [(row.kind, row.parts) for row in db.query(SmsLedger).order_by(SmsLedger.id) if row.kind != "grant"]


def _deliver(db, now=None):
    return notification_worker.run_once(
        db, lambda row: notification_templates.send_outbox_message(db, row), now=now or utcnow())


def _sms(db, visit):
    db.expire_all()
    return db.query(NotificationOutbox).filter_by(visit_id=visit.id, kind="booking_created", channel="sms").one()


def test_a_salon_without_its_own_account_sends_through_the_platform(client, db, live, platform, salon):
    _give(db, salon)
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    assert channel_chain.available(db, salon["business_id"]) == ["sms"]
    _deliver(db)
    row = _sms(db, visit)
    assert (row.status, row.provider, row.provider_message_id) == ("sent", "platform_bulkgate", "bg-1")
    _url, body = live[-1]
    assert body["application_id"] == "777" and body["application_token"] == "platform-token"
    assert body["sender_id"] == "gSystem" and "sender_id_value" not in body
    assert _left(db, salon) == 9 and _ledger(db) == [("spend", -1)]


@pytest.mark.parametrize("sender,sent", [("", ("gSystem", None)), ("+420777000111", ("gOwn", "420777000111")),
                                         ("Xtrix", ("gText", "Xtrix"))])
def test_the_platform_sender_follows_its_setting(client, db, live, platform, salon, monkeypatch, sender, sent):
    monkeypatch.setattr(settings, "bulkgate_sender", sender)
    _give(db, salon)
    _visit(client, db, salon)
    _deliver(db)
    assert (live[-1][1]["sender_id"], live[-1][1].get("sender_id_value")) == sent


def test_the_parts_are_taken_and_committed_before_the_network(client, db, platform, salon):
    _give(db, salon)
    _visit(client, db, salon)
    seen = {}

    def during():
        with SessionLocal() as other:
            # another connection sees the smaller balance and can change it: nothing is locked meanwhile
            other.execute(text("SET lock_timeout = '1s'"))
            seen["left"] = sms_balance.parts_left(other, salon["business_id"])
            other.execute(text("UPDATE sms_balances SET updated_at = now()"))
            other.rollback()

    platform["during"] = during
    _deliver(db)
    assert seen == {"left": 9}


@pytest.mark.parametrize("answer", [Answer(500, {"x": 1}), Answer(400, {"type": "invalid_phone_number"}),
                                    requests.ConnectionError("down")])
def test_what_did_not_leave_is_given_back(client, db, platform, salon, answer):
    _give(db, salon)
    _visit(client, db, salon)
    platform["answer"] = answer
    _deliver(db)
    assert _left(db, salon) == 10 and _ledger(db) == [("spend", -1), ("refund", 1)]


def test_every_new_try_is_charged_on_its_own(client, db, platform, salon):
    _give(db, salon)
    visit = _visit(client, db, salon)
    platform["answer"] = Answer(500, {"x": 1})
    _deliver(db)
    platform["answer"] = Answer()
    _deliver(db, utcnow() + timedelta(hours=1))
    assert _sms(db, visit).status == "sent"
    assert _left(db, salon) == 9 and _ledger(db) == [("spend", -1), ("refund", 1), ("spend", -1)]


def test_a_worker_that_died_after_charging_is_not_charged_again(client, db, platform, salon):
    _give(db, salon)
    visit = _visit(client, db, salon)
    assert sms_balance.reserve(db, salon["business_id"], _sms(db, visit).id, 1) == 1
    _deliver(db)
    assert _sms(db, visit).status == "sent"
    assert _left(db, salon) == 9 and _ledger(db) == [("spend", -1)]


def test_parts_of_a_message_that_was_dropped_come_back(client, db, platform, salon):
    _give(db, salon)
    row = _sms(db, _visit(client, db, salon))
    sms_balance.reserve(db, salon["business_id"], row.id, 1)
    assert sms_balance.settle_dropped(db, utcnow()) == 0  # it may still leave
    row.status, row.updated_at = "cancelled", utcnow() - timedelta(minutes=30)
    db.commit()
    assert sms_balance.settle_dropped(db, utcnow()) == 1 and sms_balance.settle_dropped(db, utcnow()) == 0
    db.commit()
    assert _left(db, salon) == 10


def test_a_number_without_a_country_code_never_leaves(client, db, live, platform, salon):
    # 777 555 444 read as an international number is a stranger in Kazakhstan
    _give(db, salon)
    visit = _visit(client, db, salon)
    _sms(db, visit).recipient = "777555444"
    db.commit()
    sent = len(live)
    _deliver(db)
    row = _sms(db, visit)
    assert (row.status, row.last_error) == ("skipped", "sms_number_not_international")
    assert len(live) == sent and _ledger(db) == []


def test_a_foreign_number_is_not_sent_at_the_czech_price(client, db, live, platform, salon):
    # a German SMS costs us more than the salon paid for it, so such a client keeps the free channels
    _give(db, salon)
    visit = _visit(client, db, salon)
    _sms(db, visit).recipient = "+4915112345678"
    db.commit()
    sent = len(live)
    _deliver(db)
    row = _sms(db, visit)
    assert (row.status, row.last_error) == ("skipped", "sms_country_not_served")
    assert len(live) == sent and _ledger(db) == []


def test_an_empty_balance_hands_the_message_to_the_email(client, db, live, platform, salon):
    _give(db, salon, 1)
    first = _visit(client, db, salon, email="jana@seznam.cz")
    second = _visit(client, db, salon, email="eva@seznam.cz")
    assert _sms(db, first).status == _sms(db, second).status == "pending"
    sent = len(live)
    _deliver(db)
    row = _sms(db, second)
    assert (row.status, row.last_error) == ("skipped", "sms_balance_empty") and len(live) == sent + 1
    assert channel_chain.advance(db, utcnow()) == 1
    db.commit()
    assert db.query(NotificationOutbox).filter_by(visit_id=second.id, kind="booking_created", channel="email").count() == 1
    assert _left(db, salon) == 0
    # and the next one starts with the e-mail right away
    third = _visit(client, db, salon, email="olga@seznam.cz")
    assert {r.channel for r in db.query(NotificationOutbox).filter_by(visit_id=third.id)} == {"email"}


def test_a_long_message_needs_all_its_parts_at_once(client, db, platform, salon):
    _give(db, salon, 2)
    row = _sms(db, _visit(client, db, salon))
    assert sms_balance.reserve(db, salon["business_id"], row.id, 3) is None
    assert _left(db, salon) == 2 and _ledger(db) == []


def test_racing_messages_never_spend_more_than_there_is(client, db, platform, salon):
    _give(db, salon, 5)

    def spend(outbox_id):
        with SessionLocal() as own:
            return sms_balance.reserve(own, salon["business_id"], outbox_id, 1)

    with ThreadPoolExecutor(max_workers=8) as pool:
        taken = list(pool.map(spend, range(1001, 1021)))
    assert sum(attempt is not None for attempt in taken) == 5
    assert _left(db, salon) == 0


def test_the_salons_own_account_leaves_the_parts_alone(client, db, live, platform, salon):
    _give(db, salon)
    _account(client, db, salon, SMS)
    visit = _visit(client, db, salon)
    _deliver(db)
    assert _sms(db, visit).provider == "salon_bulkgate" and live[-1][1]["application_id"] == "123"
    assert _left(db, salon) == 10 and _ledger(db) == []


def test_an_own_account_that_cannot_be_opened_does_not_fall_to_the_platform(client, db, live, platform, salon, monkeypatch):
    _give(db, salon)
    _account(client, db, salon, SMS)
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(""))
    sent = len(live)
    _deliver(db)
    assert _sms(db, visit).status == "skipped" and len(live) == sent and _left(db, salon) == 10


def test_without_the_platform_account_parts_are_no_use(db, platform, salon, monkeypatch):
    _give(db, salon)
    monkeypatch.setattr(settings, "bulkgate_application_token", SecretStr(""))
    assert channel_chain.available(db, salon["business_id"]) == []


def test_capture_mode_costs_nothing(client, db, live, platform, salon, monkeypatch):
    from app.api.core import notification_transport
    _give(db, salon)
    visit = _visit(client, db, salon)
    monkeypatch.setattr(settings, "notification_transport", "capture")
    monkeypatch.setattr(notification_transport, "_transport", None)
    _deliver(db)
    assert _sms(db, visit).status == "captured" and _ledger(db) == []


# delivery reports


def _hook(monkeypatch):
    monkeypatch.setattr(settings, "public_api_url", "https://api.xtrix.example/")
    url = bulkgate_reports.platform_url()
    assert url.startswith("https://api.xtrix.example/public/bulkgate/platform/")
    return url.removeprefix("https://api.xtrix.example")


def test_an_undelivered_report_gives_the_parts_back_once(client, db, platform, salon, monkeypatch):
    path = _hook(monkeypatch)
    _give(db, salon)
    visit = _visit(client, db, salon)
    _deliver(db)
    for _ in range(3):
        assert client.get(path, params={"status": "3", "smsID": "bg-1"}).status_code == 200
    assert _sms(db, visit).delivery_status == "undelivered"
    assert _left(db, salon) == 10 and _ledger(db) == [("spend", -1), ("refund", 1)]


def test_a_delivered_report_keeps_the_charge(client, db, platform, salon, monkeypatch):
    path = _hook(monkeypatch)
    _give(db, salon)
    visit = _visit(client, db, salon)
    _deliver(db)
    client.get(path, params={"status": "1", "smsID": "bg-1"})
    assert _sms(db, visit).delivery_status == "delivered" and _left(db, salon) == 9


def test_the_platform_address_is_secret_and_reaches_platform_rows_only(client, db, platform, salon, monkeypatch):
    path = _hook(monkeypatch)
    _give(db, salon)
    visit = _visit(client, db, salon)
    _deliver(db)
    assert client.get("/public/bulkgate/platform/wrong", params={"status": "3", "smsID": "bg-1"}).status_code == 404
    row = _sms(db, visit)
    row.provider = "salon_bulkgate"
    db.commit()
    client.get(path, params={"status": "3", "smsID": "bg-1"})
    assert _sms(db, visit).delivery_status is None and _left(db, salon) == 9


def test_a_refused_platform_key_is_not_blamed_on_the_salon(client, db, platform, salon):
    _give(db, salon)
    _visit(client, db, salon)
    platform["answer"] = Answer(401, {"type": "unknown_identity"})
    _deliver(db)
    assert delivery_alerts.problems(db, salon["business_id"], utcnow()) == []


# the journal and the scripts


def test_the_journal_only_grows(db, live, salon):
    _give(db, salon)
    for statement in ("UPDATE sms_ledger SET parts = 1000", "DELETE FROM sms_ledger"):
        with pytest.raises(Exception, match="append-only"):
            db.execute(text(statement))
        db.rollback()
    assert _left(db, salon) == 10


def test_a_top_up_starts_a_new_level(db, live, salon):
    _give(db, salon, 10)
    balance = db.get(SmsBalance, salon["business_id"])
    balance.low_warned_at = balance.empty_warned_at = utcnow()
    db.commit()
    _give(db, salon, 300)
    db.refresh(balance)
    assert (balance.parts_left, balance.full_level) == (310, 310)
    assert balance.low_warned_at is None and balance.empty_warned_at is None


def test_grant_script_is_a_dry_run_until_told(db, live, salon, capsys):
    from scripts import grant_sms
    args = [str(salon["business_id"]), "25", "goodwill after an outage"]
    assert grant_sms.main(args) == 0
    assert "dry run" in capsys.readouterr().out.lower() and _left(db, salon) == 0
    assert grant_sms.main([*args, "--apply"]) == 0
    assert _left(db, salon) == 25
    row = db.query(SmsLedger).one()
    assert (row.kind, row.parts, row.note) == ("grant", 25, "goodwill after an outage")
    assert grant_sms.main(["999999", "25", "nobody", "--apply"]) == 1
    with pytest.raises(SystemExit):
        grant_sms.main([str(salon["business_id"]), "-5", "minus", "--apply"])


def test_the_address_script_prints_the_hook(monkeypatch, capsys):
    from scripts import bulkgate_report_url
    monkeypatch.setattr(settings, "public_api_url", "")
    assert bulkgate_report_url.main() == 1
    monkeypatch.setattr(settings, "public_api_url", "https://api.xtrix.example")
    capsys.readouterr()
    assert bulkgate_report_url.main() == 0
    assert capsys.readouterr().out.strip() == bulkgate_reports.platform_url()
