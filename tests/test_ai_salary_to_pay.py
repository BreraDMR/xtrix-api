"""E2: the owner asks the assistant what is still to be paid to the staff.

The numbers are the saved payroll calculations minus what was already paid, per currency. A period nobody
has counted yet is not guessed, and only the owner asking about pay gets names with sums.
"""
from datetime import datetime

import pytest

from app.ai.context import build_context
from app.api.crud import crud_user
from app.db.models.business import Business
from tests.test_multi_service import _ok
from tests.test_payroll_materials import _calculate, _employee, _paid_visit

pytest_plugins = ["tests.test_multi_service"]

NOW = datetime(2026, 12, 19, 12, 0)


def _money(db, user_id, text):
    db.expire_all()
    return build_context(db, crud_user.get_active_user(db, user_id), text, locale="en", tz_name="UTC", now=NOW).get("money")


def _owner_id(client, salon):
    return _ok(client.get("/users/me", headers=salon["headers"]), "me")["id"]


def _pay(client, salon, employee, salary, amount):
    return _ok(client.post(f"/employees/{employee['id']}/salary/{salary['id']}/payments", headers=salon["headers"],
                           json={"amount": amount, "payment_date": "2026-12-01T10:00:00", "payment_method": "cash",
                                 "status": "completed"}), "payment")


@pytest.mark.parametrize("text", ["How much salary do we still owe?", "Сколько зарплаты к выплате?", "Kolik zbývá na mzdy?",
                                  "Ile wynagrodzeń do wypłaty?", "Wie viel Gehalt ist offen?"])
def test_the_owner_hears_what_is_left_to_pay(client, db, salon, text):
    employee = _employee(client, salon, "1")
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee["id"])
    _pay(client, salon, employee, salary, 20)
    currency = db.get(Business, salon["business"]["id"]).currency
    to_pay = _money(db, _owner_id(client, salon), text)["salary_to_pay"]
    assert to_pay["total"] == [{"currency": currency, "amount": "30.00"}]
    [row] = to_pay["employees"]
    assert row["name"] and row["to_pay"] == "30.00" and row["paid"] == "20.00" and row["currency"] == currency
    assert row["status"] == "draft" and row["from"] < row["to"]
    assert "not_shown" not in to_pay


def test_a_paid_salary_is_not_listed(client, db, salon):
    employee = _employee(client, salon, "2")
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee["id"])
    _pay(client, salon, employee, salary, 50)
    to_pay = _money(db, _owner_id(client, salon), "salary to pay?")["salary_to_pay"]
    assert to_pay["total"] == [] and to_pay["employees"] == []


def test_names_and_pay_stay_out_of_other_money_questions(client, db, salon):
    employee = _employee(client, salon, "3")
    _paid_visit(client, db, salon, employee)
    _calculate(client, salon, employee["id"])
    assert "salary_to_pay" not in _money(db, _owner_id(client, salon), "What's our revenue today?")


def test_staff_do_not_get_anyones_pay(client, db, salon):
    employee = _employee(client, salon, "4")
    _paid_visit(client, db, salon, employee)
    _calculate(client, salon, employee["id"])
    assert _money(db, employee["employee_user_id"], "How much salary do we owe?") is None


def test_another_salons_pay_is_never_counted(client, db, salon, make_user, headers_for):
    employee = _employee(client, salon, "5")
    _paid_visit(client, db, salon, employee)
    _calculate(client, salon, employee["id"])
    other = make_user("business_owner", email="other.pay.owner@example.com")
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon", "timezone": "Europe/Prague"},
                    headers=headers_for(other)), "business")
    to_pay = _money(db, other.id, "salary to pay?")["salary_to_pay"]
    assert to_pay["total"] == [] and to_pay["employees"] == []
