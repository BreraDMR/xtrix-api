"""R13 (22.12): masters ask for a vacation or a day off, the owner or an admin decides.

An approved request closes those days in the master's schedule. Before approving, the manager sees the visits
the master already has on those days and has to confirm they know; nothing is approved over them silently.
"""
from datetime import date, datetime, timedelta

import pytest

from app.db.models.schedule_exception import ScheduleException
from app.db.models.user import User
from app.db.models.visit import Visit
from tests.tenant_world import build_tenant

FROM = date.today() + timedelta(days=10)
TO = FROM + timedelta(days=2)


@pytest.fixture
def world(client, make_user, headers_for, db):
    a = build_tenant(client, make_user, headers_for, "Lva", "+420793")
    b = build_tenant(client, make_user, headers_for, "Lvb", "+420794")
    for t in (a, b):
        t["master"] = db.get(User, t["employee_user_id"])
        t["master_headers"] = headers_for(t["master"])
    return a, b


def _ask(client, t, **extra):
    body = {"kind": "vacation", "date_from": FROM.isoformat(), "date_to": TO.isoformat(), "note": "Sea", **extra}
    return client.post("/leave-requests/", json=body, headers=t["master_headers"])


def test_a_master_asks_and_the_owner_approves_closing_the_days(client, world, db):
    a, b = world
    r = _ask(client, a)
    assert r.status_code == 201, r.text
    request = r.json()
    assert (request["status"], request["specialist_id"], request["visits_in_period"]) == (
        "pending", a["master"].id, 0)
    mine = client.get("/leave-requests/", headers=a["master_headers"]).json()
    assert [x["id"] for x in mine] == [request["id"]]
    # masters see only their own; the other salon sees nothing
    assert client.get("/leave-requests/?scope=all", headers=a["master_headers"]).status_code == 403
    assert client.get("/leave-requests/?scope=all", headers=b["headers"]).json() == []
    assert client.post(f"/leave-requests/{request['id']}/approve", json={},
                       headers=a["master_headers"]).status_code == 403
    assert client.post(f"/leave-requests/{request['id']}/approve", json={},
                       headers=b["headers"]).status_code == 404
    pending = client.get("/leave-requests/?scope=all&status=pending", headers=a["headers"]).json()
    assert [(x["id"], x["specialist_name"]) for x in pending] == [(request["id"], "Lva Employee")]
    ok = client.post(f"/leave-requests/{request['id']}/approve", json={}, headers=a["headers"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "approved"
    closed = db.query(ScheduleException).filter(ScheduleException.specialist_id == a["master"].id).all()
    assert sorted(e.exception_date for e in closed) == [FROM, FROM + timedelta(days=1), TO]
    assert all(e.is_closed for e in closed)


def test_visits_in_those_days_are_shown_and_must_be_acknowledged(client, world, db):
    a, _ = world
    start = datetime.combine(FROM + timedelta(days=1), datetime.min.time()) + timedelta(hours=11)
    db.add(Visit(client_id=a["client"]["id"], specialist_id=a["master"].id, business_id=a["business"]["id"],
                 date_start=start, date_end=start + timedelta(hours=1), price=100, status="planned",
                 currency_snapshot="EUR"))
    db.commit()
    request = _ask(client, a).json()
    assert request["visits_in_period"] == 1
    visits = client.get(f"/leave-requests/{request['id']}/visits", headers=a["headers"])
    assert visits.status_code == 200, visits.text
    assert [v["client_name"] for v in visits.json()] == ["Lva Klientka"]
    blocked = client.post(f"/leave-requests/{request['id']}/approve", json={}, headers=a["headers"])
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["error"]["detail"]["code"] == "leave_has_visits"
    ok = client.post(f"/leave-requests/{request['id']}/approve", json={"acknowledge_visits": True},
                     headers=a["headers"])
    assert ok.status_code == 200, ok.text


def test_a_day_with_custom_hours_becomes_closed(client, world, db):
    a, _ = world
    from datetime import time
    db.add(ScheduleException(specialist_id=a["master"].id, exception_date=FROM, is_closed=False,
                             start_time=time(10), end_time=time(14), reason="short day"))
    db.commit()
    request = _ask(client, a).json()
    assert client.post(f"/leave-requests/{request['id']}/approve", json={}, headers=a["headers"]).status_code == 200
    day = db.query(ScheduleException).filter(ScheduleException.specialist_id == a["master"].id,
                                             ScheduleException.exception_date == FROM).one()
    db.refresh(day)
    assert day.is_closed and day.start_time is None


def test_reject_cancel_and_overlap(client, world, db):
    a, _ = world
    first = _ask(client, a).json()
    again = _ask(client, a, date_from=TO.isoformat(), date_to=(TO + timedelta(days=1)).isoformat())
    assert again.status_code == 409
    assert again.json()["error"]["detail"]["code"] == "leave_overlap"
    no = client.post(f"/leave-requests/{first['id']}/reject", json={"note": "Busy week"}, headers=a["headers"])
    assert no.status_code == 200, no.text
    assert (no.json()["status"], no.json()["decision_note"]) == ("rejected", "Busy week")
    # rejected days are free to ask again; the master takes their own pending request back
    second = _ask(client, a, kind="day_off").json()
    gone = client.post(f"/leave-requests/{second['id']}/cancel", headers=a["master_headers"])
    assert gone.status_code == 200 and gone.json()["status"] == "cancelled"
    # an approved one is taken back by a manager and the days open again
    third = _ask(client, a).json()
    client.post(f"/leave-requests/{third['id']}/approve", json={}, headers=a["headers"])
    assert client.post(f"/leave-requests/{third['id']}/cancel", headers=a["master_headers"]).status_code == 403
    assert client.post(f"/leave-requests/{third['id']}/cancel", headers=a["headers"]).status_code == 200
    assert db.query(ScheduleException).filter(ScheduleException.specialist_id == a["master"].id).count() == 0


def test_bad_periods_are_refused(client, world):
    a, _ = world
    assert _ask(client, a, date_to=(FROM - timedelta(days=1)).isoformat()).status_code == 422
    assert _ask(client, a, date_to=(FROM + timedelta(days=93)).isoformat()).status_code == 422
    assert _ask(client, a, date_from=(date.today() - timedelta(days=2)).isoformat()).status_code == 422
    assert _ask(client, a, kind="holiday").status_code == 422


def test_taking_back_an_approval_gives_back_the_days_as_they_were(client, world, db):
    a, _ = world
    from datetime import time
    db.add(ScheduleException(specialist_id=a["master"].id, exception_date=FROM, is_closed=False,
                             start_time=time(10), end_time=time(14), reason="short day"))
    db.add(ScheduleException(specialist_id=a["master"].id, exception_date=TO, is_closed=True, reason="dentist"))
    db.commit()
    request = _ask(client, a).json()
    assert client.post(f"/leave-requests/{request['id']}/approve", json={}, headers=a["headers"]).status_code == 200
    assert client.post(f"/leave-requests/{request['id']}/cancel", headers=a["headers"]).status_code == 200
    db.expire_all()
    days = {e.exception_date: e for e in db.query(ScheduleException).filter(
        ScheduleException.specialist_id == a["master"].id)}
    assert sorted(days) == [FROM, TO]
    short = days[FROM]
    assert (short.is_closed, short.start_time, short.end_time, short.reason) == (False, time(10), time(14), "short day")
    assert (days[TO].is_closed, days[TO].reason) == (True, "dentist")
