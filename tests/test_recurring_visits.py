"""H1: recurring visits - one request books a series, each visit through the ordinary booking checks.

A taken time is skipped and reported, not forced; the wall-clock time stays the same across the
clock change; "this and the following" cancels the rest of the series and leaves the past alone.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.db.models.visit import Visit
from tests.tenant_world import build_tenant

PRAGUE = ZoneInfo("Europe/Prague")


def _salon(client, make_user, headers_for, name, prefix):
    t = build_tenant(client, make_user, headers_for, name, prefix)
    r = client.put(f"/businesses/{t['business']['id']}", json={"timezone": "Europe/Prague"}, headers=t["headers"])
    assert r.status_code == 200, r.text
    return t


def _body(t, start_local, **rule):
    start = start_local.replace(tzinfo=PRAGUE)
    visit = {"client_id": t["client"]["id"], "specialist_id": t["owner"].id, "service_id": t["service"]["id"],
             "date_start": start.isoformat(), "date_end": (start + timedelta(hours=1)).isoformat(), "price": 100}
    return {"visit": visit, "every": "week", "interval": 1, "count": 4, **rule}


def test_a_weekly_series_keeps_the_wall_clock_across_the_clock_change(client, db, make_user, headers_for):
    t = _salon(client, make_user, headers_for, "Alpha", "+42070071")
    # Tuesdays 10:00 Prague from 15 Oct 2030; summer time ends on 27 Oct
    first = datetime(2030, 10, 15, 10, 0)
    r = client.post("/visits/series", json=_body(t, first), headers=t["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["created"]) == 4 and body["skipped"] == []
    db.expire_all()
    rows = db.query(Visit).filter(Visit.series_id == body["series_id"]).order_by(Visit.date_start).all()
    local = [row.date_start.replace(tzinfo=ZoneInfo("UTC")).astimezone(PRAGUE) for row in rows]
    assert [(v.day, v.hour) for v in local] == [(15, 10), (22, 10), (29, 10), (5, 10)]
    assert {row.business_id for row in rows} == {t["business"]["id"]}

    shown = client.get(f"/visits/series/{body['series_id']}", headers=t["headers"])
    assert shown.status_code == 200 and [v["id"] for v in shown.json()["visits"]] == [row.id for row in rows]


def test_a_taken_time_is_skipped_and_reported(client, db, make_user, headers_for):
    t = _salon(client, make_user, headers_for, "Alpha", "+42070072")
    first = datetime(2030, 3, 4, 15, 0)
    taken = first + timedelta(days=14)
    blocker = _body(t, taken)["visit"]
    assert client.post("/visits/", json=blocker, headers=t["headers"]).status_code == 200
    body = client.post("/visits/series", json=_body(t, first), headers=t["headers"]).json()
    assert len(body["created"]) == 3
    assert len(body["skipped"]) == 1 and body["skipped"][0]["code"] == "time_slot_taken"
    assert body["skipped"][0]["date_start"].startswith("2030-03-18")


def test_daily_every_other_day(client, db, make_user, headers_for):
    t = _salon(client, make_user, headers_for, "Alpha", "+42070073")
    body = client.post("/visits/series", json=_body(t, datetime(2030, 5, 6, 9, 0), every="day", interval=2, count=3),
                       headers=t["headers"]).json()
    db.expire_all()
    starts = [v.date_start.date().isoformat() for v in
              db.query(Visit).filter(Visit.series_id == body["series_id"]).order_by(Visit.date_start)]
    assert starts == ["2030-05-06", "2030-05-08", "2030-05-10"]


def test_cancel_this_and_the_following(client, db, make_user, headers_for):
    t = _salon(client, make_user, headers_for, "Alpha", "+42070074")
    body = client.post("/visits/series", json=_body(t, datetime(2030, 6, 3, 11, 0)), headers=t["headers"]).json()
    ids = body["created"]
    r = client.post(f"/visits/series/{body['series_id']}/cancel", json={"from_visit_id": ids[2]}, headers=t["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["cancelled"] == ids[2:]
    db.expire_all()
    assert [db.get(Visit, i).status for i in ids] == ["planned", "planned", "cancelled", "cancelled"]


def test_limits_and_another_salon(client, db, make_user, headers_for):
    a = _salon(client, make_user, headers_for, "Alpha", "+42070075")
    b = _salon(client, make_user, headers_for, "Beta", "+42070076")
    for bad in ({"count": 1}, {"count": 53}, {"interval": 0}, {"interval": 13}, {"every": "month"}):
        assert client.post("/visits/series", json=_body(a, datetime(2030, 7, 1, 9, 0), **bad),
                           headers=a["headers"]).status_code == 422, bad
    # B books with A's client: refused before anything is created
    foreign = _body(b, datetime(2030, 7, 1, 9, 0))
    foreign["visit"]["client_id"] = a["client"]["id"]
    assert client.post("/visits/series", json=foreign, headers=b["headers"]).status_code in (403, 404)
    series = client.post("/visits/series", json=_body(a, datetime(2030, 7, 1, 9, 0)), headers=a["headers"]).json()
    assert client.get(f"/visits/series/{series['series_id']}", headers=b["headers"]).status_code == 404
    assert client.post(f"/visits/series/{series['series_id']}/cancel", json={},
                       headers=b["headers"]).status_code == 404
    db.expire_all()
    assert db.query(Visit).filter(Visit.series_id == series["series_id"], Visit.status == "cancelled").count() == 0


def test_a_visit_says_which_series_it_is_in(client, db, make_user, headers_for):
    t = _salon(client, make_user, headers_for, "Alpha", "+42070077")
    body = client.post("/visits/series", json=_body(t, datetime(2030, 8, 5, 9, 0)), headers=t["headers"]).json()
    shown = client.get(f"/visits/{body['created'][1]}", headers=t["headers"])
    assert shown.status_code == 200 and shown.json()["series_id"] == body["series_id"]
    assert client.get(f"/visits/{t['visit']['id']}", headers=t["headers"]).json()["series_id"] is None
