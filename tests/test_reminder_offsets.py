"""R18: a salon sends up to three reminders, each N hours before the visit (zhaloby-crm.md, topic 8).

Without the setting nothing changes: one reminder the day before at `reminder_time`. With it, every
offset is its own reminder, planned once; a move re-plans all of them, a cancel cancels all of them,
and the ones already in the past are not created.
"""
from datetime import timedelta

from app.api.core import notification_events
from tests.test_notification_acceptance import (  # noqa: F401 - fixtures
    _booked_visit, _deliver, _enable, _rows, _token_from, capture, no_network,
)
from tests.test_public_booking_acceptance import _local_utc, _ok, _salon
from app.db.models.visit import Visit


def _pending(db, visit_id):
    return sorted((r for r in _rows(db, visit_id, notification_events.KIND_REMINDER) if r.status == "pending"),
                  key=lambda r: r.scheduled_at)


def test_offsets_are_off_by_default(client, make_user, headers_for, capture):  # noqa: F811
    salon = _salon(client, make_user, headers_for, "Offdef")
    current = _ok(client.get("/businesses/me/notification-settings", headers=salon["headers"]), "get")
    assert current["reminder_hours_before"] is None


def test_each_offset_is_one_reminder_and_moves_with_the_visit(client, db, make_user, headers_for, capture, no_network):  # noqa: F811
    salon = _salon(client, make_user, headers_for, "Offsets")
    _enable(client, salon, reminder_hours_before=[24, 2])
    _booked_visit(client, db, salon, days=3)
    visit = db.query(Visit).filter(Visit.business_id == salon["business"]["id"]).one()
    reminders = _pending(db, visit.id)
    assert [visit.date_start - r.scheduled_at for r in reminders] == [timedelta(hours=24), timedelta(hours=2)]
    assert len({r.event_key for r in reminders}) == 2

    _deliver()
    raw = _token_from(capture.messages()[-1])
    target, _day = _local_utc(days_ahead=4, hour=11)
    _ok(client.post("/public/booking-management/reschedule", json={"start": target},
                    headers={"X-Booking-Token": raw}), "move")
    db.expire_all()
    moved = db.get(Visit, visit.id)
    reminders = _pending(db, visit.id)
    assert [moved.date_start - r.scheduled_at for r in reminders] == [timedelta(hours=24), timedelta(hours=2)]
    # the job sweep keeps them (they are written for the new time)
    _deliver()
    assert len(_pending(db, visit.id)) == 2
    _ok(client.post("/public/booking-management/cancel", headers={"X-Booking-Token": raw}), "cancel")
    assert _pending(db, visit.id) == []


def test_switching_back_plans_the_day_before_again(client, db, make_user, headers_for, capture, no_network):  # noqa: F811
    salon = _salon(client, make_user, headers_for, "Offback")
    _enable(client, salon, reminder_hours_before=[48])
    _booked_visit(client, db, salon, days=3)
    visit = db.query(Visit).filter(Visit.business_id == salon["business"]["id"]).one()
    assert [visit.date_start - r.scheduled_at for r in _pending(db, visit.id)] == [timedelta(hours=48)]
    _enable(client, salon, reminder_hours_before=None, reminder_time="09:00")
    [reminder] = _pending(db, visit.id)
    assert reminder.event_key == notification_events.reminder_event_key(visit)


def test_bad_offsets_are_refused(client, make_user, headers_for, capture):  # noqa: F811
    salon = _salon(client, make_user, headers_for, "Offbad")
    for bad in ([0], [169], [1, 2, 3, 4], [5, 5]):
        r = client.put("/businesses/me/notification-settings", json={"reminder_hours_before": bad},
                       headers=salon["headers"])
        assert r.status_code == 422, (bad, r.text)
