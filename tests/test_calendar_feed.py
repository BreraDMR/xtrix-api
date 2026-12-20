"""H2: a specialist's visits as a calendar link for the phone (ICS).

The link is a secret: only its digest is stored, the owner of the link can rotate or revoke it, and the
events carry the service and the time - never the client's name or contacts, because the feed ends up
in Google or Apple calendars outside Xtrix.
"""
from datetime import timedelta
from urllib.parse import urlsplit

from app.api.core.clock import utcnow
from tests.tenant_world import build_tenant


def _path(url):
    return urlsplit(url).path


def test_the_feed_lists_my_visits_without_client_data(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070081")
    b = build_tenant(client, make_user, headers_for, "Beta", "+42070082")
    assert client.get("/users/me/calendar-feed", headers=a["headers"]).json() == {"active": False, "created_at": None}
    made = client.post("/users/me/calendar-feed", headers=a["headers"])
    assert made.status_code == 200, made.text
    url = made.json()["url"]
    assert "/calendar/" in url and url.endswith(".ics")
    assert client.get("/users/me/calendar-feed", headers=a["headers"]).json()["active"] is True

    start = (utcnow() + timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0)
    cancelled = client.post("/visits/", headers=a["headers"], json={
        "client_id": a["client"]["id"], "specialist_id": a["owner"].id, "service_id": a["service"]["id"],
        "date_start": start.isoformat(), "date_end": (start + timedelta(hours=1)).isoformat(), "price": 1}).json()
    client.put(f"/visits/{cancelled['id']}", json={"status": "cancelled"}, headers=a["headers"])

    feed = client.get(_path(url))
    assert feed.status_code == 200, feed.text
    assert feed.headers["content-type"].startswith("text/calendar")
    text = feed.text
    assert text.startswith("BEGIN:VCALENDAR") and text.rstrip().endswith("END:VCALENDAR")
    assert f"UID:visit-{a['visit']['id']}@xtrix" in text
    assert f"visit-{cancelled['id']}@xtrix" not in text
    assert f"visit-{b['visit']['id']}@xtrix" not in text
    assert "SUMMARY:Alpha" in text  # the service name
    for leak in (a["client"]["full_name"], a["client"]["contact_phone"], a["client"]["contact_email"]):
        assert leak not in text


def test_rotate_and_revoke_kill_the_old_link(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070083")
    first = _path(client.post("/users/me/calendar-feed", headers=a["headers"]).json()["url"])
    second = _path(client.post("/users/me/calendar-feed", headers=a["headers"]).json()["url"])
    assert first != second
    assert client.get(first).status_code == 404 and client.get(second).status_code == 200
    assert client.delete("/users/me/calendar-feed", headers=a["headers"]).status_code == 200
    assert client.get(second).status_code == 404
    assert client.get("/public/calendar/not-a-real-token-at-all.ics").status_code == 404
