"""One call for the calendar day: work hours, blocks and day-offs of many masters at once.

The day view used to ask three endpoints per master; with a few hundred masters that is
hundreds of requests per screen. The batch endpoint keeps the per-master rules: the same
people are visible, the rest is refused as a whole.
"""
from datetime import date, datetime, timedelta

from sqlalchemy import event

from app.db.session import engine
from tests.tenant_world import build_tenant

DAY = date(2027, 3, 10)


def _schedule(client, headers, specialist_id):
    def ok(r):
        assert r.status_code in (200, 201), r.text
        return r.json()

    ok(client.post("/schedules/work", json={
        "weekday": DAY.weekday(), "start_time": "09:00", "end_time": "17:00", "specialist_id": specialist_id,
    }, headers=headers))
    at = datetime(DAY.year, DAY.month, DAY.day, 12)
    near = ok(client.post("/schedules/blocks", json={
        "start": at.isoformat(), "end": (at + timedelta(hours=1)).isoformat(), "specialist_id": specialist_id,
        "reason": "lunch",
    }, headers=headers))
    far = ok(client.post("/schedules/blocks", json={
        "start": (at + timedelta(days=40)).isoformat(), "end": (at + timedelta(days=40, hours=1)).isoformat(),
        "specialist_id": specialist_id, "reason": "later",
    }, headers=headers))
    ok(client.post("/schedules/exceptions", json={
        "exception_date": DAY.isoformat(), "is_closed": True, "specialist_id": specialist_id,
    }, headers=headers))
    ok(client.post("/schedules/exceptions", json={
        "exception_date": (DAY + timedelta(days=5)).isoformat(), "is_closed": True, "specialist_id": specialist_id,
    }, headers=headers))
    return near["id"], far["id"]


def _get(client, headers, ids, day_from=DAY, day_to=DAY):
    return client.get("/schedules/calendar", params={
        "specialist_id": ids, "date_from": day_from.isoformat(), "date_to": day_to.isoformat(),
    }, headers=headers)


def test_owner_gets_the_whole_day_of_every_master_in_one_call(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070011")
    owner_id, emp_id = a["owner"].id, a["employee_user_id"]
    near_own, far_own = _schedule(client, a["headers"], owner_id)
    near_emp, _ = _schedule(client, a["headers"], emp_id)

    r = _get(client, a["headers"], [owner_id, emp_id])

    assert r.status_code == 200, r.text
    by_id = {row["specialist_id"]: row for row in r.json()}
    assert set(by_id) == {owner_id, emp_id}
    own = by_id[owner_id]
    assert [w["weekday"] for w in own["work"]] == [DAY.weekday()]
    # blocks far from the asked days are not shipped, near ones are
    assert [b["id"] for b in own["blocks"]] == [near_own]
    assert [e["exception_date"] for e in own["exceptions"]] == [DAY.isoformat()]
    assert [b["id"] for b in by_id[emp_id]["blocks"]] == [near_emp]


def test_a_master_without_any_schedule_still_gets_a_row(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070011")

    r = _get(client, a["headers"], [a["employee_user_id"]])

    assert r.status_code == 200, r.text
    assert r.json() == [{"specialist_id": a["employee_user_id"], "work": [], "blocks": [], "exceptions": []}]


def test_one_foreign_master_refuses_the_whole_call(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070011")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070022")
    _schedule(client, a["headers"], a["employee_user_id"])

    r = _get(client, b["headers"], [b["employee_user_id"], a["employee_user_id"]])

    assert r.status_code == 403
    assert "Alpha" not in r.text and "lunch" not in r.text


def test_a_master_sees_only_their_own_day(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070011")
    spec = a["specialist"]

    assert _get(client, a["specialist_headers"], [spec.id]).status_code == 200
    assert _get(client, a["specialist_headers"], [spec.id, a["owner"].id]).status_code == 403


def test_the_number_of_queries_does_not_grow_with_masters(client, make_user, headers_for, db):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070011")
    ids = [a["owner"].id, a["employee_user_id"]]
    for n in range(6):
        r = client.post("/employees/create-with-user", json={
            "full_name": f"Extra {n}", "email": f"extra{n}@example.com", "phone": f"+420700339{n:02d}",
            "position": "stylist", "base_salary": 1000,
        }, headers=a["headers"])
        assert r.status_code in (200, 201), r.text
        emp = r.json().get("employee", r.json())
        ids.append(emp.get("employee_user_id") or emp.get("user_id"))
    for specialist_id in ids:
        _schedule(client, a["headers"], specialist_id)

    def count(asked):
        statements = []

        def record(_conn, _cursor, statement, *_args):
            statements.append(statement)
        event.listen(engine, "before_cursor_execute", record)
        try:
            r = _get(client, a["headers"], asked)
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert r.status_code == 200, r.text
        assert len(r.json()) == len(asked)
        return len(statements)

    assert count(ids) == count(ids[:2])


def test_limits_on_the_request(client, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)

    assert _get(client, h, list(range(1, 102))).status_code == 422
    assert _get(client, h, [owner.id], DAY, DAY - timedelta(days=1)).status_code == 422
    assert _get(client, h, [owner.id], DAY, DAY + timedelta(days=40)).status_code == 422
