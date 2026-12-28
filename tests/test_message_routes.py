"""Where each kind of client message goes (XT-1228).

The owner picks a route per message: free (e-mail and the salon's bot), SMS or WhatsApp when that did not reach the
client, SMS or WhatsApp first, or nothing. A route whose paid channel can't send now behaves like free, so a client
is never left without the message. A salon with the older channel chain and no routes keeps its chain.
"""
# ruff: noqa: F811 - fixtures of the neighbours are imported by name
from datetime import timedelta

import pytest

from app.api.core import channel_chain, notification_events, notification_scheduler, notification_templates
from app.api.core import notification_worker
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.business import Business
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.client import Client
from app.db.models.client_telegram_link import ClientTelegramLink
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visit import Visit
from app.db.models.visit_event import VisitEvent
from tests.test_channel_chain import SMS, WHATSAPP, _account, _chain, _visit, live, salon  # noqa: F401 - fixtures

URL = "/businesses/me/message-routes"
KINDS = ("booking_created", "booking_reminder", "booking_changed", "booking_cancelled", "waitlist_offer")


def _get(client, salon):
    r = client.get(URL, headers=salon["headers"])
    assert r.status_code == 200, r.text
    return {item["kind"]: item for item in r.json()["items"]}


def _put(client, salon, **routes):
    r = client.put(URL, json={"routes": routes}, headers=salon["headers"])
    assert r.status_code == 200, r.text
    return {item["kind"]: item for item in r.json()["items"]}


def _rows(db, visit, kind="booking_created"):
    """Live rows of one message kind by channel; cancelled ones are left out."""
    db.expire_all()
    return {row.channel: row for row in db.query(NotificationOutbox).filter_by(visit_id=visit.id, kind=kind)
            if row.status != "cancelled"}


def _advance(db, now=None):
    queued = channel_chain.advance(db, now or utcnow())
    db.commit()
    return queued


def _fail(db, row, error="smtp_error"):
    row.status, row.last_error = "failed", error
    db.commit()


def _deliver(db, now=None):
    return notification_worker.run_once(
        db, lambda row: notification_templates.send_outbox_message(db, row), now=now or utcnow())


# the table the owner sees


def test_the_defaults_and_what_can_be_chosen(client, db, live, salon):
    items = _get(client, salon)
    assert {kind: items[kind]["route"] for kind in KINDS} == {
        "booking_created": "free", "booking_reminder": "free", "booking_changed": "free",
        "booking_cancelled": "free", "waitlist_offer": "free"}
    assert all(items[kind]["editable"] for kind in KINDS)
    assert [o["route"] for o in items["booking_reminder"]["options"]] == [
        "free", "sms_backup", "sms", "whatsapp_backup", "whatsapp", "off"]
    assert [o["route"] for o in items["waitlist_offer"]["options"]] == ["free", "sms", "off"]
    for kind in ("client_portal_login", "chat_reply", "campaign"):
        assert items[kind]["editable"] is False and items[kind]["route"] is None and items[kind]["options"] == []
    assert items["campaign"]["purpose"] == "marketing" and items["client_portal_login"]["channels"] == ["email"]


def _options(items, kind="booking_reminder"):
    return {o["route"]: (o["available"], o["reason"]) for o in items[kind]["options"]}


def test_options_say_why_they_do_not_work_yet(client, db, live, salon, monkeypatch):
    options = _options(_get(client, salon))
    assert options["free"] == options["off"] == (True, None)
    assert options["whatsapp"] == options["whatsapp_backup"] == (False, "whatsapp_not_connected")
    assert options["sms"] == options["sms_backup"] == (False, "sms_no_credit")
    _account(client, db, salon, SMS)
    _account(client, db, salon, WHATSAPP)
    options = _options(_get(client, salon))
    assert all(available for available, _reason in options.values())
    monkeypatch.setattr(settings, "channel_chain_delivery_enabled", False)
    options = _options(_get(client, salon))
    assert options["sms"] == (False, "sms_delivery_off") and options["whatsapp"][0] is False


def test_bought_sms_stay_put_until_the_owner_picks_them(client, db, live, salon):
    _account(client, db, salon, SMS)
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    for kind in ("booking_created", "booking_reminder"):
        _fail(db, _rows(db, visit, kind)["email"])
    assert _advance(db) == 0 and _advance(db, _reminder_time(db, visit)) == 0
    phone_only = _visit(client, db, salon)
    assert _rows(db, phone_only) == {} == _rows(db, phone_only, "booking_reminder")


def test_a_partial_update_keeps_the_other_routes(client, db, live, salon):
    assert _put(client, salon, booking_created="off")["booking_created"]["route"] == "off"
    items = _put(client, salon, booking_reminder="sms")
    assert items["booking_created"]["route"] == "off" and items["booking_reminder"]["route"] == "sms"
    assert _get(client, salon)["booking_changed"]["route"] == "free"


@pytest.mark.parametrize("routes", [
    {"booking_created": "pigeon"}, {"campaign": "free"}, {"chat_reply": "sms"}, {"nothing": "free"},
    {"waitlist_offer": "sms_backup"}, {"waitlist_offer": "whatsapp"}, {"booking_created": None},
])
def test_an_unknown_kind_or_route_is_refused(client, live, salon, routes):
    assert client.put(URL, json={"routes": routes}, headers=salon["headers"]).status_code == 422


def test_whatsapp_needs_the_salons_account_but_a_saved_choice_can_be_sent_back(client, db, live, salon):
    r = client.put(URL, json={"routes": {"booking_reminder": "whatsapp"}}, headers=salon["headers"])
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "channel_chain_account_missing"
    _account(client, db, salon, WHATSAPP)
    _put(client, salon, booking_reminder="whatsapp")
    db.query(BusinessChannelAccount).delete()
    db.commit()
    assert _put(client, salon, booking_reminder="whatsapp", booking_created="free")["booking_reminder"]["route"] == "whatsapp"


def test_only_the_owner_sees_and_changes_routes(client, db, live, salon, make_user, headers_for):
    stranger = headers_for(make_user("specialist"))
    assert client.get(URL, headers=stranger).status_code == 403
    assert client.put(URL, json={"routes": {"booking_created": "off"}}, headers=stranger).status_code == 403
    other = make_user("business_owner")
    client.post("/businesses/", json={"name": "Jiny", "business_type": "salon"}, headers=headers_for(other))
    r = client.put(URL, json={"routes": {"booking_created": "off"}, "business_id": salon["business_id"]},
                   headers=headers_for(other))
    assert r.status_code in (200, 422)
    assert _get(client, salon)["booking_created"]["route"] == "free"


# free, backup, first


def test_a_reminder_falls_back_to_sms_where_picked_and_the_untouched_confirmation_does_not(client, db, live, salon):
    _account(client, db, salon, SMS)
    _put(client, salon, booking_reminder="sms_backup")
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    assert set(_rows(db, visit)) == {"email"} == set(_rows(db, visit, "booking_reminder"))
    _fail(db, _rows(db, visit)["email"])
    _fail(db, _rows(db, visit, "booking_reminder")["email"])
    assert _advance(db) == 1
    assert set(_rows(db, visit)) == {"email"}
    assert set(_rows(db, visit, "booking_reminder")) == {"email", "sms"}
    unreachable = _visit(client, db, salon)
    assert _rows(db, unreachable) == {} and set(_rows(db, unreachable, "booking_reminder")) == {"sms"}


def test_sms_first_then_email_when_it_did_not_get_there(client, db, live, salon):
    _account(client, db, salon, SMS)
    _put(client, salon, booking_created="sms")
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    assert set(_rows(db, visit)) == {"sms"}
    _deliver(db)
    row = _rows(db, visit)["sms"]
    assert row.status == "sent" and _advance(db) == 0
    row.delivery_status = "delivered"
    db.commit()
    assert _advance(db) == 0
    row.delivery_status = "undelivered"
    db.commit()
    assert _advance(db) == 1 and _advance(db) == 0
    assert _rows(db, visit)["email"].recipient == "jana@seznam.cz"


def test_a_client_with_only_the_bot_gets_it_there_when_sms_failed(client, db, live, salon, monkeypatch):
    _account(client, db, salon, SMS)
    _put(client, salon, booking_created="sms")
    monkeypatch.setattr(notification_events, "_telegram_chat", lambda *_args: 4242)
    visit = _visit(client, db, salon)
    assert set(_rows(db, visit)) == {"sms"}
    _fail(db, _rows(db, visit)["sms"], "bulkgate_http:500")
    assert _advance(db) == 1
    assert _rows(db, visit)["telegram"].recipient == "4242"


def test_sms_that_cannot_leave_behaves_like_free(client, db, live, salon, monkeypatch):
    _put(client, salon, booking_created="sms", booking_reminder="sms")
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    assert set(_rows(db, visit)) == {"email"} == set(_rows(db, visit, "booking_reminder"))
    _account(client, db, salon, SMS)
    monkeypatch.setattr(settings, "channel_chain_delivery_enabled", False)
    visit = _visit(client, db, salon, email="eva@seznam.cz")
    assert set(_rows(db, visit)) == {"email"}


@pytest.mark.parametrize("trouble", ["switch", "account"])
def test_an_sms_already_queued_turns_into_an_email_when_sms_goes_away(client, db, live, salon, monkeypatch, trouble):
    _account(client, db, salon, SMS)
    _put(client, salon, booking_created="sms")
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    if trouble == "switch":
        monkeypatch.setattr(settings, "channel_chain_delivery_enabled", False)
    else:
        db.query(BusinessChannelAccount).delete()
        db.commit()
    _deliver(db)
    assert _rows(db, visit)["sms"].status == "skipped" and live == []
    assert _advance(db) == 1 and "email" in _rows(db, visit)


def test_a_changed_route_never_costs_the_client_a_queued_message(client, db, live, salon):
    _account(client, db, salon, SMS)
    _put(client, salon, booking_created="sms")
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    _put(client, salon, booking_created="free")
    _deliver(db)
    assert _rows(db, visit)["sms"].last_error == "channel_route_changed" and live == []
    assert _advance(db) == 1 and "email" in _rows(db, visit)


def test_a_message_that_is_no_longer_true_is_not_handed_on(client, db, live, salon):
    _account(client, db, salon, SMS)
    _put(client, salon, booking_created="sms_backup")
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    _fail(db, _rows(db, visit)["email"])
    assert _advance(db, visit.date_start + timedelta(minutes=1)) == 0
    db.get(Visit, visit.id).status = "cancelled"
    db.commit()
    assert _advance(db) == 0


# reminders


def _reminder_time(db, visit):
    return max(row.scheduled_at for row in _rows(db, visit, "booking_reminder").values()) + timedelta(minutes=1)


def test_an_sms_reminder_really_leaves(client, db, live, salon):
    _account(client, db, salon, SMS)
    _put(client, salon, booking_reminder="sms")
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    assert set(_rows(db, visit, "booking_reminder")) == {"sms"}
    notification_scheduler.sync_reminders(db)
    assert set(_rows(db, visit, "booking_reminder")) == {"sms"}
    _deliver(db, _reminder_time(db, visit))
    assert _rows(db, visit, "booking_reminder")["sms"].status == "sent"


def test_a_reminder_queued_long_ago_still_falls_back(client, db, live, salon):
    _account(client, db, salon, SMS)
    _put(client, salon, booking_reminder="sms_backup")
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    row = _rows(db, visit, "booking_reminder")["email"]
    row.created_at = utcnow() - timedelta(days=20)
    _fail(db, row)
    assert _advance(db, _reminder_time(db, visit)) == 1
    assert "sms" in _rows(db, visit, "booking_reminder")


def test_the_sweep_leaves_a_reminder_on_its_way_alone(client, db, live, salon):
    """The sweep runs every few minutes: it must not take back a retry or the SMS that follows a failed e-mail."""
    _account(client, db, salon, SMS)
    _put(client, salon, booking_reminder="sms_backup")
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    due = _reminder_time(db, visit)
    email = _rows(db, visit, "booking_reminder")["email"]
    email.attempts, email.scheduled_at, email.last_error = 1, due + timedelta(minutes=5), "smtp_error"
    db.commit()
    notification_scheduler.sync_reminders(db, now=due)
    notification_events.ensure_reminder(db, db.get(Business, salon["business_id"]), db.get(Visit, visit.id), now=due)
    db.commit()
    assert _rows(db, visit, "booking_reminder")["email"].status == "pending"
    _fail(db, _rows(db, visit, "booking_reminder")["email"])
    assert _advance(db, due) == 1
    notification_events.ensure_reminder(db, db.get(Business, salon["business_id"]), db.get(Visit, visit.id), now=due)
    db.commit()
    assert _rows(db, visit, "booking_reminder")["sms"].status == "pending"
    # a moved visit still takes everything back
    db.get(Visit, visit.id).status = "cancelled"
    db.commit()
    notification_events.ensure_reminder(db, db.get(Business, salon["business_id"]), db.get(Visit, visit.id), now=due)
    db.commit()
    assert "sms" not in _rows(db, visit, "booking_reminder")


def test_saving_a_route_moves_the_waiting_reminders(client, db, live, salon):
    _account(client, db, salon, SMS)
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    for route, channel in (("sms", "sms"), ("free", "email"), ("sms", "sms"), ("sms_backup", "email")):
        _put(client, salon, booking_reminder=route)
        assert set(_rows(db, visit, "booking_reminder")) == {channel}, route
    # and the parked copy does not stop the fallback
    _put(client, salon, booking_reminder="sms")
    _fail(db, _rows(db, visit, "booking_reminder")["sms"], "bulkgate_http:500")
    assert _advance(db) == 1
    assert _rows(db, visit, "booking_reminder")["email"].status == "pending"


def test_reminders_pick_sms_up_when_it_becomes_available(client, db, live, salon):
    _put(client, salon, booking_reminder="sms")
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    assert set(_rows(db, visit, "booking_reminder")) == {"email"}
    _account(client, db, salon, SMS)
    notification_scheduler.sync_reminders(db)
    assert set(_rows(db, visit, "booking_reminder")) == {"sms"}


# off


def test_off_queues_nothing_and_takes_back_what_waits(client, db, live, salon):
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    assert _rows(db, visit) and _rows(db, visit, "booking_reminder")
    _put(client, salon, booking_created="off", booking_reminder="off")
    assert _rows(db, visit) == {} == _rows(db, visit, "booking_reminder")
    notification_scheduler.sync_reminders(db)
    assert _rows(db, visit, "booking_reminder") == {}
    other = _visit(client, db, salon, email="eva@seznam.cz")
    assert _rows(db, other) == {} == _rows(db, other, "booking_reminder")
    notification_events.queue_booking_changed(db, db.get(Business, salon["business_id"]), db.get(Visit, other.id),
                                              db.get(Client, other.client_id))
    db.commit()
    assert set(_rows(db, other, "booking_changed")) == {"email"}


def test_the_worker_checks_off_before_sending(client, db, live, salon):
    visit = _visit(client, db, salon, email="jana@seznam.cz")
    _put(client, salon, booking_created="off")
    db.query(NotificationOutbox).filter_by(visit_id=visit.id, kind="booking_created").update({"status": "pending"})
    db.commit()
    assert _deliver(db)["cancelled"] == 1
    assert _rows(db, visit) == {}


def test_the_feature_switched_off_means_free_for_everything(client, db, live, salon):
    _put(client, salon, booking_created="sms")
    r = client.put("/businesses/me/features/message_routes", json={"enabled": False}, headers=salon["headers"])
    assert r.status_code == 200, r.text
    assert {item["route"] for item in _get(client, salon).values() if item["editable"]} == {"free"}


# the older chain


def test_a_salon_with_the_chain_keeps_it_until_it_picks_a_route(client, db, live, salon):
    _account(client, db, salon, SMS)
    _account(client, db, salon, WHATSAPP)
    _chain(client, salon, ["whatsapp", "sms"])
    assert _get(client, salon)["booking_created"]["route"] == "whatsapp_backup"
    assert _get(client, salon)["waitlist_offer"]["route"] == "free"
    _put(client, salon, booking_reminder="free")
    visit = _visit(client, db, salon)
    assert set(_rows(db, visit)) == {"whatsapp"} and _rows(db, visit, "booking_reminder") == {}
    _fail(db, _rows(db, visit)["whatsapp"], "twilio_http:500")
    assert _advance(db) == 1 and set(_rows(db, visit)) == {"whatsapp", "sms"}


def test_a_chain_the_owner_switched_off_stays_off(client, db, live, salon):
    _account(client, db, salon, SMS)
    _chain(client, salon, ["sms"], enabled=False)
    assert _get(client, salon)["booking_reminder"]["route"] == "free"
    assert _rows(db, _visit(client, db, salon), "booking_reminder") == {}


# the last 30 days, for the forecast


def test_the_table_counts_the_messages_of_the_last_30_days(client, db, live, salon, monkeypatch):
    now = utcnow()
    with_email = _visit(client, db, salon, email="jana@seznam.cz")
    phone_only = _visit(client, db, salon)
    past = [(with_email, 3, "completed"), (phone_only, 4, "completed"), (phone_only, 5, "cancelled"),
            (phone_only, 40, "completed")]
    for index, (source, days, status) in enumerate(past):
        start = now - timedelta(days=days, hours=index)
        db.add(Visit(business_id=salon["business_id"], client_id=source.client_id, specialist_id=salon["owner"].id,
                     date_start=start, date_end=start + timedelta(hours=1), status=status, price=500, source="online",
                     created_at=start - timedelta(days=5)))
    # what a client moved and cancelled is in the visit's events, whatever the visit says today
    for index, kind in enumerate(("rescheduled", "rescheduled", "cancelled")):
        db.add(VisitEvent(business_id=salon["business_id"], visit_id=(with_email, phone_only, phone_only)[index].id,
                          event_type=kind, event_key=f"visit:test:{index}"))
    db.commit()
    items = _get(client, salon)
    # the two booked now and the three booked and held within the month; the oldest one is out
    assert (items["booking_created"]["messages_30d"], items["booking_created"]["unreachable_30d"]) == (5, 3)
    assert (items["booking_reminder"]["messages_30d"], items["booking_reminder"]["unreachable_30d"]) == (2, 1)
    assert (items["booking_changed"]["messages_30d"], items["booking_changed"]["unreachable_30d"]) == (2, 1)
    assert (items["booking_cancelled"]["messages_30d"], items["booking_cancelled"]["unreachable_30d"]) == (1, 1)
    db.add(ClientTelegramLink(business_id=salon["business_id"], client_id=phone_only.client_id, chat_id=77))
    db.commit()
    assert _get(client, salon)["booking_created"]["unreachable_30d"] == 3  # no working bot, the chat is no use
    from app.api.core import salon_telegram
    monkeypatch.setattr(salon_telegram, "working_bot", lambda *_args: object())
    assert _get(client, salon)["booking_created"]["unreachable_30d"] == 0
    # two reminders a visit are two messages
    client.put("/businesses/me/notification-settings", json={"reminder_hours_before": [24, 2]}, headers=salon["headers"])
    assert _get(client, salon)["booking_reminder"]["messages_30d"] == 4


def test_the_table_does_not_ask_the_database_per_visit(client, db, live, salon):
    from sqlalchemy import event

    from app.db.session import engine

    def queries():
        seen = []
        event.listen(engine, "before_cursor_execute", listener := lambda *args: seen.append(args[2]))
        try:
            _get(client, salon)
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        return len(seen)

    _visit(client, db, salon)
    before = queries()
    for _ in range(4):
        _visit(client, db, salon)
    assert queries() == before
