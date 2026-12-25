"""XT-1209: the «Business: up to N employees» plans differ only in N, so N is kept (behind PLAN_EMPLOYEE_LIMITS_ENABLED,
off by default until switched on): a full salon can't add or bring back an employee, and a plan change can't go
below the active staff. Nobody already over the limit is fired; trials and plans without a number have no limit."""
import pytest

from app.api.core.config import settings
from app.api.crud import crud_subscription
from app.db.models.employee import Employee
from app.db.models.subscription import Subscription
from app.db.models.user import User
from tests.test_stripe_billing import billing, stripe_sub  # noqa: F401 - fixture
from tests.test_stripe_plan_change import live  # noqa: F401 - fixture


@pytest.fixture
def limits_on(monkeypatch):
    monkeypatch.setattr(settings, "plan_employee_limits_enabled", True)


def _paid(db, owner, code):
    for sub in db.query(Subscription).filter_by(user_id=owner.id):
        sub.status = "expired"
    plan = crud_subscription.get_plan_by_code(db, code)
    db.add(Subscription(user_id=owner.id, plan_id=plan.id, status="active", provider="stripe", is_trial=False,
                        external_id=f"sub_xt1209_{owner.id}"))
    db.commit()


def _hire(client, headers, n):
    return client.post("/employees/create-with-user", headers=headers,
                       json={"full_name": f"Staff {n}", "email": f"xt1209.staff{n}@example.com"})


def test_a_full_salon_cannot_add_a_fourth_employee(client, db, make_user, headers_for, limits_on):
    owner = make_user("business_owner")
    _paid(db, owner, "admin_up_to_3_employees")
    headers = headers_for(owner)
    for n in range(3):
        assert _hire(client, headers, n).status_code == 200
    refused = _hire(client, headers, 3)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["detail"] == {"code": "employee_limit_reached", "limit": 3, "active": 3}
    # refused before anything was made: no account left behind
    assert db.query(User).filter(User.email == "xt1209.staff3@example.com").count() == 0


def test_a_freed_place_can_be_taken_but_a_fired_one_not_brought_back_over_it(client, db, make_user, headers_for, limits_on):
    owner = make_user("business_owner")
    _paid(db, owner, "admin_up_to_3_employees")
    headers = headers_for(owner)
    ids = [_hire(client, headers, n).json()["employee"]["id"] for n in range(3)]
    assert client.delete(f"/employees/{ids[0]}", headers=headers).status_code == 200
    assert _hire(client, headers, 9).status_code == 200
    back = client.put(f"/employees/{ids[0]}", headers=headers, json={"is_active": True})
    assert back.status_code == 409, back.text
    assert back.json()["error"]["detail"]["code"] == "employee_limit_reached"
    assert db.get(Employee, ids[0]).is_active is False
    # an update that does not bring anyone back is not counted
    assert client.put(f"/employees/{ids[1]}", headers=headers, json={"position": "Senior"}).status_code == 200


def test_no_limit_without_the_switch_or_without_a_number(client, db, make_user, headers_for, monkeypatch):
    owner = make_user("business_owner")
    _paid(db, owner, "admin_up_to_3_employees")
    headers = headers_for(owner)
    for n in range(4):
        assert _hire(client, headers, n).status_code == 200
    monkeypatch.setattr(settings, "plan_employee_limits_enabled", True)
    other = make_user("business_owner", email="xt1209.unlimited@example.com")
    _paid(db, other, "admin_unlimited_monthly")
    for n in range(4):
        assert _hire(client, headers_for(other), 10 + n).status_code == 200


def test_a_plan_change_cannot_go_below_the_active_staff(client, db, billing, live, make_user, limits_on):  # noqa: F811
    sub = stripe_sub(db)
    sub.plan_id = crud_subscription.get_plan_by_code(db, "admin_up_to_15_employees").id
    for n in range(8):
        staff = make_user("specialist", email=f"xt1209.plan{n}@example.com")
        db.add(Employee(business_owner_id=billing["owner"].id, employee_user_id=staff.id, is_active=True))
    db.commit()
    before = len(billing["calls"])
    target = crud_subscription.get_plan_by_code(db, "admin_up_to_7_employees")
    r = client.post(f"/subscriptions/{sub.id}/change-plan", json={"plan_id": target.id}, headers=billing["headers"])
    assert r.status_code == 400, r.text
    assert r.json()["error"]["detail"] == {"code": "plan_too_small_for_staff", "limit": 7, "active": 8}
    assert len(billing["calls"]) == before and not live
