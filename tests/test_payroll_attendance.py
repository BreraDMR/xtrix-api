"""F1.2c: pay for coming to work and the guaranteed minimum, as Altegio's "attendance" block: a sum per hour or per
shift by the employee's work schedule in the period (weekly hours, a day's exception wins), and a minimum the
period's pay is topped up to. Both in the rule's currency, as automatic adjustment lines; tips are not part of
what the minimum guarantees."""
from datetime import time, timedelta

import pytest

from app.db.models.schedule_exception import ScheduleException
from app.db.models.work_schedule import WorkSchedule
from tests.test_multi_service import _ok
from tests.test_payroll_materials import _calculate, _employee, _paid_visit
from tests.test_payroll_planned import _planned, _step
from tests.test_payroll_rules import _currency, _on_rule, _rule
from tests.test_payroll_tips import _settings, _tip

pytest_plugins = ["tests.test_multi_service"]


def _schedule(db, employee, start=time(9), end=time(17)):
    db.add_all([WorkSchedule(specialist_id=employee['employee_user_id'], weekday=day, start_time=start, end_time=end)
                for day in range(7)])
    db.commit()


def _lines(client, salon, employee_id, salary, kind):
    rows = _ok(client.get(f"/employees/{employee_id}/salary/{salary['id']}/adjustments",
                          headers=salon['headers']), 'adjustments')
    return [row['amount'] for row in rows if row['type'] == kind]


# the test period runs from 10:00 the day before to 10:00 the day after: 7 + 8 + 1 hours on a 9-17 schedule
@pytest.mark.parametrize('kind, value, paid', [('hour', 10, 160), ('shift', 50, 150)])
def test_attendance_is_paid_by_the_schedule(client, db, salon, kind, value, paid):
    employee = _employee(client, salon, '1')
    _schedule(db, employee)
    _on_rule(client, salon, employee, currency=_currency(client, salon), attendance={'kind': kind, 'value': value})
    salary = _calculate(client, salon, employee['id'])
    assert _lines(client, salon, employee['id'], salary, 'attendance') == [pytest.approx(paid)]
    assert salary['total_with_adjustments'] == pytest.approx(paid)


def test_a_day_off_in_the_exceptions_is_not_paid(client, db, salon):
    employee = _employee(client, salon, '2')
    _schedule(db, employee)
    db.add(ScheduleException(specialist_id=employee['employee_user_id'], exception_date=salon['local_day'],
                             is_closed=True))
    db.commit()
    _on_rule(client, salon, employee, currency=_currency(client, salon), attendance={'kind': 'hour', 'value': 10})
    salary = _calculate(client, salon, employee['id'])
    assert _lines(client, salon, employee['id'], salary, 'attendance') == [pytest.approx(80)]


def test_without_a_schedule_there_is_nothing_to_pay(client, db, salon):
    employee = _employee(client, salon, '3')
    _on_rule(client, salon, employee, currency=_currency(client, salon), attendance={'kind': 'hour', 'value': 10})
    salary = _calculate(client, salon, employee['id'])
    assert _lines(client, salon, employee['id'], salary, 'attendance') == []


def test_the_minimum_tops_the_pay_up_without_counting_tips(client, db, salon):
    _settings(client, salon, tips_enabled=True)
    employee = _employee(client, salon, '4')
    _on_rule(client, salon, employee, currency=_currency(client, salon), minimum=100)
    visit = _paid_visit(client, db, salon, employee)
    _ok(_tip(client, salon, visit, 20), 'tip')
    salary = _calculate(client, salon, employee['id'])
    assert salary['commission_amount'] == pytest.approx(30)
    assert _lines(client, salon, employee['id'], salary, 'minimum') == [pytest.approx(70)]
    assert salary['total_with_adjustments'] == pytest.approx(120)


def test_the_minimum_counts_attendance_and_stays_away_when_reached(client, db, salon):
    employee = _employee(client, salon, '5')
    _schedule(db, employee)
    _on_rule(client, salon, employee, currency=_currency(client, salon), minimum=150,
             attendance={'kind': 'shift', 'value': 50})
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])  # 30 + 150
    assert _lines(client, salon, employee['id'], salary, 'minimum') == []
    assert salary['total_with_adjustments'] == pytest.approx(180)


def test_a_recount_replaces_the_lines(client, db, salon):
    employee = _employee(client, salon, '6')
    _on_rule(client, salon, employee, currency=_currency(client, salon), minimum=100)
    salary = _calculate(client, salon, employee['id'])
    assert _lines(client, salon, employee['id'], salary, 'minimum') == [pytest.approx(100)]
    _paid_visit(client, db, salon, employee)
    again = _calculate(client, salon, employee['id'])
    assert _lines(client, salon, employee['id'], again, 'minimum') == [pytest.approx(70)]


def test_attendance_and_minimum_need_a_currency_and_stay_out_of_criteria(client, db, salon):
    assert _rule(client, salon, attendance={'kind': 'hour', 'value': 10}).status_code == 422
    assert _rule(client, salon, minimum=100).status_code == 422
    assert _rule(client, salon, currency='EUR', attendance={'kind': 'day', 'value': 10}).status_code == 422
    currency = _currency(client, salon)
    base = _ok(_rule(client, salon), 'rule')
    with_minimum = _ok(_rule(client, salon, currency=currency, minimum=100), 'rule')
    refused = _planned(client, salon, base, [_step(with_minimum, metric='services', above=1)])
    assert refused.status_code == 422
