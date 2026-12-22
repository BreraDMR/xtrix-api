"""R10 (22.12): how much of their working time the salon's masters are booked.

Working time comes from the weekly schedule and its day exceptions, minus blocked time (breaks); booked time is
the visits and chain items of the master with their buffers, overlaps counted once. The report gives each master
the total, by weekday and by hour of the salon's day. Booked time outside the schedule is shown apart.
"""
from datetime import date, datetime, time, timedelta

import pytest

from app.db.models.block_slot import BlockSlot
from app.db.models.business import Business
from app.db.models.schedule_exception import ScheduleException
from app.db.models.user import User
from app.db.models.visit import Visit
from app.db.models.visit_item import VisitItem
from app.db.models.work_schedule import WorkSchedule
from tests.tenant_world import build_tenant

MONDAY = date(2026, 12, 7)   # Prague is UTC+1 in December


def _utc(hour, minute=0, day=MONDAY):
    return datetime.combine(day, time(hour, minute)) - timedelta(hours=1)


@pytest.fixture
def world(client, make_user, headers_for, db):
    a = build_tenant(client, make_user, headers_for, "Loada", "+420771")
    b = build_tenant(client, make_user, headers_for, "Loadb", "+420772")
    db.get(Business, a["business"]["id"]).timezone = "Europe/Prague"
    emp = a["employee_user_id"]
    db.add_all([WorkSchedule(specialist_id=emp, weekday=0, start_time=time(9), end_time=time(13)),
                WorkSchedule(specialist_id=emp, weekday=0, start_time=time(14), end_time=time(18)),
                BlockSlot(specialist_id=emp, start=_utc(16), end=_utc(17), reason="training")])
    client_id = a["client"]["id"]
    plain = Visit(client_id=client_id, specialist_id=emp, business_id=a["business"]["id"], date_start=_utc(9),
                  date_end=_utc(10), price=50, status="completed", currency_snapshot="EUR")
    cancelled = Visit(client_id=client_id, specialist_id=emp, business_id=a["business"]["id"], date_start=_utc(11),
                      date_end=_utc(12), price=50, status="cancelled", currency_snapshot="EUR")
    # a chain: the employee's part first, then the owner's
    chain = Visit(client_id=client_id, specialist_id=emp, business_id=a["business"]["id"], date_start=_utc(15),
                  date_end=_utc(16), price=80, status="planned", currency_snapshot="EUR")
    db.add_all([plain, cancelled, chain])
    db.commit()
    first = db.query(VisitItem).filter(VisitItem.visit_id == chain.id).one()
    first.date_end, first.duration_minutes = _utc(15, 30), 30
    db.flush()
    db.add(VisitItem(visit_id=chain.id, position=1, specialist_id=a["owner"].id, duration_minutes=30,
                     date_start=_utc(15, 30), date_end=_utc(16)))
    db.commit()
    a["emp_headers"] = headers_for(db.get(User, emp))
    return a, b


def _report(client, headers, day_from=MONDAY, day_to=MONDAY):
    return client.get("/analytics/staff-load", params={"date_from": day_from.isoformat(), "date_to": day_to.isoformat()},
                      headers=headers)


def test_booked_share_of_working_time(client, world):
    a, _ = world
    r = _report(client, a["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["timezone"] == "Europe/Prague"
    masters = {m["specialist_id"]: m for m in body["masters"]}
    emp = masters[a["employee_user_id"]]
    # 9-13 and 14-18 minus the 16-17 block; 9-10 (once) and the 15:00 chain item
    assert (emp["available_minutes"], emp["booked_minutes"], emp["outside_minutes"]) == (420, 90, 0)
    assert emp["load_percent"] == pytest.approx(21.4, abs=0.05)
    monday = next(d for d in emp["by_weekday"] if d["weekday"] == 0)
    assert (monday["available_minutes"], monday["booked_minutes"]) == (420, 90)
    hours = {h["hour"]: (h["available_minutes"], h["booked_minutes"]) for h in emp["by_hour"]}
    assert hours[9] == (60, 60) and hours[13] == (0, 0) and hours[15] == (60, 30) and hours[16] == (0, 0)
    # the owner has no schedule: the chain's second item is booked outside working time
    owner = masters[a["owner"].id]
    assert (owner["available_minutes"], owner["booked_minutes"], owner["outside_minutes"]) == (0, 0, 30)
    assert owner["load_percent"] is None


def test_a_day_off_takes_the_day_out(client, db, world):
    a, _ = world
    db.add(ScheduleException(specialist_id=a["employee_user_id"], exception_date=MONDAY, is_closed=True))
    db.commit()
    emp = next(m for m in _report(client, a["headers"]).json()["masters"] if m["specialist_id"] == a["employee_user_id"])
    assert (emp["available_minutes"], emp["booked_minutes"], emp["outside_minutes"]) == (0, 0, 90)


def test_a_week_sums_the_days(client, world):
    a, _ = world
    body = _report(client, a["headers"], MONDAY, MONDAY + timedelta(days=13)).json()
    emp = next(m for m in body["masters"] if m["specialist_id"] == a["employee_user_id"])
    assert emp["available_minutes"] == 420 + 480 and emp["booked_minutes"] == 90


def test_only_the_salons_masters_and_only_for_managers(client, world):
    a, b = world
    ids = {m["specialist_id"] for m in _report(client, a["headers"]).json()["masters"]}
    assert b["employee_user_id"] not in ids and b["owner"].id not in ids
    assert _report(client, a["emp_headers"]).status_code == 403
    assert _report(client, a["headers"], MONDAY, MONDAY + timedelta(days=100)).status_code == 422
    assert _report(client, a["headers"], MONDAY, MONDAY - timedelta(days=1)).status_code == 422
