"""W78 (BK review 19.11, leftover 3): the link's readiness looks at real free time.

"A service and a schedule" was all the owner was told, so a master working half an hour
for a 60-minute service, or a schedule beyond the booking horizon, still read as ready
while every guest saw empty days. The settings now carry the first salon day with free
time, computed the same way the public slots are.
"""
from datetime import datetime, time, timedelta

from app.db.models.work_schedule import WorkSchedule
from tests.test_public_booking_acceptance import PRAGUE, _ok, _salon

SETTINGS = "/businesses/me/public-booking"


def _first_public_day(client, salon):
    today = datetime.now(PRAGUE).date()
    params = {"service_id": salon["service"]["id"], "date_from": today.isoformat(),
              "date_to": (today + timedelta(days=13)).isoformat()}
    days = _ok(client.get(f"/public/booking/{salon['slug']}/slots", params=params), "slots")["days"]
    return next((day["date"] for day in days if day["slots"]), None)


def test_settings_name_the_first_day_a_guest_can_book(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Ready")
    settings = _ok(client.get(SETTINGS, headers=salon["headers"]), "settings")
    assert settings["has_schedule"] is True
    assert settings["first_free_day"] is not None
    assert settings["first_free_day"] == _first_public_day(client, salon)
    # the switch answers with the same settings
    switched = _ok(client.put(SETTINGS, json={"is_enabled": False}, headers=salon["headers"]), "disable")
    assert switched["first_free_day"] == settings["first_free_day"]


def test_a_schedule_too_short_for_any_service_is_not_ready(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, "Short")
    rows = db.query(WorkSchedule).filter(WorkSchedule.specialist_id == salon["owner"].id).all()
    for row in rows:
        row.start_time, row.end_time = time(9, 0), time(9, 30)
    db.commit()

    settings = _ok(client.get(SETTINGS, headers=salon["headers"]), "settings")
    assert settings["has_bookable_service"] is True
    assert settings["has_schedule"] is True
    assert settings["first_free_day"] is None
    assert _first_public_day(client, salon) is None


def test_no_schedule_means_no_free_day(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, "NoWork")
    db.query(WorkSchedule).filter(WorkSchedule.specialist_id == salon["owner"].id).delete()
    db.commit()
    settings = _ok(client.get(SETTINGS, headers=salon["headers"]), "settings")
    assert settings["has_schedule"] is False
    assert settings["first_free_day"] is None


def test_the_salon_and_the_guest_are_told_whether_e_mails_go_out(client, make_user, headers_for, monkeypatch):
    """A new salon has client e-mails off: its owner sees that by the link, and the guest is not promised a letter."""
    from app.api.core import notification_preferences
    from tests.test_public_booking_acceptance import _body, _book, _local_utc
    monkeypatch.setattr(notification_preferences, "channel_ready", lambda channel: channel == "email")
    salon = _salon(client, make_user, headers_for, "Mails")

    def book(hour, **extra):
        body = _body(salon, _local_utc(hour=hour)[0], f"mails-{hour}-key", **extra)
        return _ok(_book(client, salon, body), "booking")["confirmation_email"]
    assert _ok(client.get(SETTINGS, headers=salon["headers"]), "settings")["guest_emails_on"] is False
    assert book(10) is False
    assert client.put("/businesses/me/notification-settings", json={"is_enabled": True, "channel": "email"},
                      headers=salon["headers"]).status_code == 200
    assert _ok(client.get(SETTINGS, headers=salon["headers"]), "settings")["guest_emails_on"] is True
    assert book(12) is True
    assert book(14, email=None, phone="+420777333444") is False
