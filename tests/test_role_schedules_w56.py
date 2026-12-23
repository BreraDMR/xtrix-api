"""W56: the "settings" section of a role lets a staff member keep the salon masters' schedules.

"view" reads the week, breaks, day-offs and the calendar of the salon's masters; "edit" changes them. The staff
list such a role needs comes without pay (salary, percentage, notes, permissions). Staff without a role and
roles without the section keep their own schedule only; a payroll role still sees the pay.
"""
from datetime import date, timedelta

import pytest

from app.db.models.user import User


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    _ok(client.post("/businesses/", json={"name": "Schedule Salon", "business_type": "salon"}, headers=h))
    keeper = _ok(client.post("/employees/create-with-user", json={
        "full_name": "Desk Admin", "email": "desk.admin.w56@example.com", "base_salary": 0}, headers=h))
    master = _ok(client.post("/employees/create-with-user", json={
        "full_name": "Busy Master", "email": "busy.master.w56@example.com", "base_salary": 30000,
        "commission_percentage": 40, "notes": "pay note"}, headers=h))
    keeper = keeper.get("employee", keeper)
    master = master.get("employee", master)
    stranger = make_user("specialist")
    return {"h": h, "owner": owner, "keeper": keeper, "master_id": master["employee_user_id"],
            "kh": headers_for(db.get(User, keeper["employee_user_id"])), "stranger_id": stranger.id}


def _role(client, salon, role):
    _ok(client.put(f"/employees/{salon['keeper']['id']}", json={"role": role}, headers=salon["h"]))


def _custom(client, salon, **sections):
    role = _ok(client.post("/businesses/me/roles", json={
        "name": "Sched " + " ".join(f"{k}={v}" for k, v in sections.items()),
        "sections": {"visits": "view", **sections}}, headers=salon["h"]))
    _role(client, salon, role["ref"])


def _reads(client, salon, specialist_id):
    kh = salon["kh"]
    day = date.today()
    return [
        client.get("/schedules/work", params={"specialist_id": specialist_id}, headers=kh).status_code,
        client.get("/schedules/blocks", params={"specialist_id": specialist_id}, headers=kh).status_code,
        client.get("/schedules/exceptions", params={"specialist_id": specialist_id}, headers=kh).status_code,
        client.get("/schedules/calendar", params={"specialist_id": specialist_id, "date_from": day.isoformat(),
                                                  "date_to": (day + timedelta(days=6)).isoformat()},
                   headers=kh).status_code,
    ]


def _writes(client, salon, specialist_id):
    kh = salon["kh"]
    later = date.today() + timedelta(days=10)
    work = client.post("/schedules/work", json={"specialist_id": specialist_id, "weekday": 2,
                                                "start_time": "09:00", "end_time": "17:00"}, headers=kh)
    codes = [work.status_code]
    if work.status_code in (200, 201):
        ws = work.json()["id"]
        codes.append(client.put(f"/schedules/work/{ws}", json={"end_time": "18:00"}, headers=kh).status_code)
        codes.append(client.delete(f"/schedules/work/{ws}", headers=kh).status_code)
    codes.append(client.post("/schedules/exceptions", json={"specialist_id": specialist_id,
                                                            "exception_date": later.isoformat()},
                             headers=kh).status_code)
    codes.append(client.post("/schedules/blocks", json={
        "specialist_id": specialist_id, "start": f"{later.isoformat()}T12:00:00Z",
        "end": f"{later.isoformat()}T13:00:00Z", "reason": "Lunch"}, headers=kh).status_code)
    return codes


def test_settings_edit_keeps_the_masters_schedules(client, salon):
    _custom(client, salon, settings="edit")
    assert set(_reads(client, salon, salon["master_id"])) == {200}
    assert set(_writes(client, salon, salon["master_id"])) <= {200, 201}
    assert set(_reads(client, salon, salon["owner"].id)) == {200}
    assert 403 in _reads(client, salon, salon["stranger_id"])
    assert set(_writes(client, salon, salon["stranger_id"])) == {403}


def test_the_ready_admin_role_keeps_them_too(client, salon):
    _role(client, salon, "admin")
    assert set(_writes(client, salon, salon["master_id"])) <= {200, 201}


def test_settings_view_reads_only(client, salon):
    _custom(client, salon, settings="view")
    assert set(_reads(client, salon, salon["master_id"])) == {200}
    assert set(_writes(client, salon, salon["master_id"])) == {403}


def test_the_staff_list_of_a_settings_role_has_no_pay(client, salon):
    _custom(client, salon, settings="view")
    rows = _ok(client.get("/employees/", params={"is_active": True}, headers=salon["kh"]))
    master = next(row for row in rows if row["employee_user_id"] == salon["master_id"])
    assert master["employee_user"]["full_name"] == "Busy Master"
    assert not master.get("base_salary") and not master.get("base_salary_exact")
    assert not master.get("commission_percentage") and master.get("notes") is None
    assert master.get("permissions") is None


def test_a_payroll_role_still_sees_the_pay(client, salon):
    _role(client, salon, "accountant")
    rows = _ok(client.get("/employees/", params={"is_active": True}, headers=salon["kh"]))
    master = next(row for row in rows if row["employee_user_id"] == salon["master_id"])
    assert master["base_salary"] == 30000


@pytest.mark.parametrize("who", ["no-role", "master"])
def test_others_keep_their_own_schedule_only(client, salon, who):
    if who == "master":
        _role(client, salon, "master")
    assert set(_reads(client, salon, salon["master_id"])) == {403}
    assert set(_writes(client, salon, salon["master_id"])) == {403}
    assert client.get("/employees/", headers=salon["kh"]).status_code == 403
    own = salon["keeper"]["employee_user_id"]
    assert set(_reads(client, salon, own)) == {200}


def test_an_employee_account_with_the_section_keeps_them_too(client, db, salon):
    """Staff on the old "employee" account (not "specialist") were turned away from every schedule screen."""
    _custom(client, salon, settings="edit")
    keeper = db.get(User, salon["keeper"]["employee_user_id"])
    keeper.role = "employee"
    db.commit()
    assert set(_reads(client, salon, salon["master_id"])) == {200}
    assert set(_writes(client, salon, salon["master_id"])) <= {200, 201}
    assert set(_writes(client, salon, salon["stranger_id"])) == {403}
