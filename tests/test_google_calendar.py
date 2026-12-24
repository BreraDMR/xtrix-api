"""H3: a master's visits written into their own Google Calendar - one way, Xtrix -> Google.

The master connects their Google account (scope calendar.app.created only), Xtrix makes a calendar "Xtrix"
there and keeps the master's visits in it: created, moved, cancelled. Nothing is read back. Without a Google
OAuth client in the settings the whole thing is off. Google itself is the stub here - there is no key yet.
"""
import base64
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import SecretStr

from app.api.core import google_calendar
from app.api.core.config import settings
from app.db.models.google_calendar import GoogleCalendarEvent, GoogleCalendarLink
from tests.tenant_world import build_tenant

KEY = "g1:" + base64.urlsafe_b64encode(b"G" * 32).decode().rstrip("=")
REDIRECT = "https://app.example.com/settings/google-calendar"


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(KEY))
    monkeypatch.setattr(settings, "google_calendar_client_id", "cal-client.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "google_calendar_client_secret", SecretStr("cal-secret"))
    monkeypatch.setattr(settings, "google_calendar_redirect_uri", REDIRECT)
    fake = google_calendar.FakeGoogleCalendar()
    monkeypatch.setattr(google_calendar, "api", lambda: fake)
    return fake


def _connect(client, tenant, fake):
    url = client.post("/users/me/google-calendar/connect", headers=tenant["headers"])
    assert url.status_code == 200, url.text
    state = parse_qs(urlsplit(url.json()["url"]).query)["state"][0]
    done = client.post("/users/me/google-calendar/callback", json={"code": fake.GOOD_CODE, "state": state},
                       headers=tenant["headers"])
    assert done.status_code == 200, done.text
    return done.json()


def _sync(db, fake):
    db.expire_all()
    return google_calendar.sync_pending(db, api=fake)


def _move(client, tenant, visit, hours):
    start = google_calendar.parse_utc(visit["date_start"]) + timedelta(hours=hours)
    response = client.put(f"/visits/{visit['id']}", headers=tenant["headers"], json={
        "date_start": start.isoformat(), "date_end": (start + timedelta(hours=1)).isoformat()})
    assert response.status_code == 200, response.text
    return start


def test_it_is_off_without_a_google_client(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070091")
    state = client.get("/users/me/google-calendar", headers=a["headers"])
    assert state.status_code == 200, state.text
    assert state.json()["available"] is False and state.json()["connected"] is False
    assert client.post("/users/me/google-calendar/connect", headers=a["headers"]).status_code == 503
    assert google_calendar.run_scheduled() == {"skipped": True}


def test_connect_asks_only_for_app_calendars_and_fills_the_xtrix_calendar(client, db, make_user, headers_for,
                                                                         google):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070092")
    b = build_tenant(client, make_user, headers_for, "Beta", "+42070093")
    assert client.get("/users/me/google-calendar", headers=a["headers"]).json()["available"] is True

    url = urlsplit(client.post("/users/me/google-calendar/connect", headers=a["headers"]).json()["url"])
    query = parse_qs(url.query)
    assert url.netloc == "accounts.google.com"
    assert query["scope"] == ["https://www.googleapis.com/auth/calendar.app.created"]
    assert query["access_type"] == ["offline"] and query["redirect_uri"] == [REDIRECT]
    assert query["client_id"] == ["cal-client.apps.googleusercontent.com"]

    state = _connect(client, a, google)
    assert state["connected"] is True and state["status"] == "active"
    assert [cal["summary"] for cal in google.calendars.values()] == ["Xtrix"]
    link = db.query(GoogleCalendarLink).filter(GoogleCalendarLink.user_id == a["owner"].id).one()
    assert google.REFRESH_TOKEN.encode() not in bytes(link.ciphertext)  # kept encrypted

    stats = _sync(db, google)
    assert stats["written"] == 1
    (event,) = google.events_of(link.calendar_id)
    assert event["summary"] == a["service"]["name"]
    assert event["start"]["dateTime"].startswith(a["visit"]["date_start"][:16])
    text = repr(event)
    for leak in (a["client"]["full_name"], a["client"]["contact_phone"], a["client"]["contact_email"]):
        assert leak not in text
    # Beta's master did not connect: nothing of theirs goes anywhere
    assert all(b["service"]["name"] != e["summary"] for e in google.all_events())


def test_a_moved_visit_moves_and_a_cancelled_one_disappears(client, db, make_user, headers_for, google):
    a = build_tenant(client, make_user, headers_for, "Gamma", "+42070094")
    _connect(client, a, google)
    _sync(db, google)
    calendar_id = db.query(GoogleCalendarLink).filter(GoogleCalendarLink.user_id == a["owner"].id).one().calendar_id

    start = _move(client, a, a["visit"], 3)
    assert _sync(db, google)["written"] == 1
    (event,) = google.events_of(calendar_id)
    assert event["start"]["dateTime"].startswith(start.strftime("%Y-%m-%dT%H:%M"))
    assert _sync(db, google) == {"written": 0, "removed": 0, "retried": 0}  # nothing left to do

    assert client.put(f"/visits/{a['visit']['id']}", json={"status": "cancelled"},
                      headers=a["headers"]).status_code == 200
    assert _sync(db, google)["removed"] == 1
    assert google.events_of(calendar_id) == []
    assert db.query(GoogleCalendarEvent).count() == 0


def test_google_trouble_is_retried_and_a_revoked_grant_stops_the_link(client, db, make_user, headers_for, google):
    a = build_tenant(client, make_user, headers_for, "Delta", "+42070095")
    _connect(client, a, google)
    google.down = True
    assert _sync(db, google)["retried"] == 1
    row = db.query(GoogleCalendarEvent).one()
    assert row.pending is True and row.attempts == 1
    assert _sync(db, google)["retried"] == 0  # waits for its next attempt

    google.down = False
    google.revoked.add(google.REFRESH_TOKEN)
    db.query(GoogleCalendarEvent).update({"next_attempt_at": None})
    db.commit()
    _sync(db, google)
    state = client.get("/users/me/google-calendar", headers=a["headers"]).json()
    assert state["connected"] is True and state["status"] == "revoked"  # the master has to connect again
    assert google.all_events() == []


def test_a_bad_or_foreign_state_is_refused_and_disconnect_forgets_everything(client, db, make_user, headers_for,
                                                                             google):
    a = build_tenant(client, make_user, headers_for, "Eps", "+42070096")
    b = build_tenant(client, make_user, headers_for, "Zeta", "+42070097")
    url = client.post("/users/me/google-calendar/connect", headers=a["headers"]).json()["url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    for headers, value in ((a["headers"], "forged"), (b["headers"], state)):
        bad = client.post("/users/me/google-calendar/callback", json={"code": google.GOOD_CODE, "state": value},
                          headers=headers)
        assert bad.status_code == 400, bad.text
    assert google.calendars == {}

    _connect(client, a, google)
    _sync(db, google)
    gone = client.delete("/users/me/google-calendar", headers=a["headers"])
    assert gone.status_code == 200 and gone.json()["connected"] is False
    assert db.query(GoogleCalendarLink).count() == 0 and db.query(GoogleCalendarEvent).count() == 0
    assert google.REFRESH_TOKEN in google.revoked  # the grant is handed back to Google
