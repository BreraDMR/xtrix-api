"""F2: the lines of a payroll calculation - each own service of each completed visit in the calculation's currency:
the date, the service, its quoted price, the base it is paid from (its part of the visit's payment), how it is
paid (percent or fixed sum) and the sum, with the visit's marks. Written again on every recount; readable by
whoever may read the calculation, the master included."""
from datetime import timedelta

import pytest

from tests.test_multi_service import _chain_body, _ok
from tests.test_payroll_materials import _calculate, _employee, _paid_visit
from tests.test_payroll_rules import _currency, _on_rule

pytest_plugins = ["tests.test_multi_service"]


def _lines(client, headers, employee_id, salary):
    return _ok(client.get(f"/employees/{employee_id}/salary/{salary['id']}/lines", headers=headers), 'lines')


def test_each_paid_visit_is_a_line_with_its_base_rate_and_sum(client, db, salon):
    employee = _employee(client, salon, '1')
    first = _paid_visit(client, db, salon, employee, price=100)
    second = _paid_visit(client, db, salon, employee, price=40, hours=2)
    salary = _calculate(client, salon, employee['id'])
    lines = _lines(client, salon['headers'], employee['id'], salary)
    assert [line['visit_id'] for line in lines] == [first['id'], second['id']]
    line = lines[0]
    assert line['service_id'] == salon['first']['id'] and line['service_name']
    assert line['price'] == pytest.approx(100) and line['base'] == pytest.approx(100)
    assert line['kind'] == 'percent' and line['value'] == pytest.approx(50) and line['amount'] == pytest.approx(50)
    assert line['marks'] == []
    assert sum(line['amount'] for line in lines) == pytest.approx(salary['commission_amount'])


def test_a_visit_without_a_payment_is_marked(client, db, salon):
    employee = _employee(client, salon, '2')
    visit = _ok(client.post('/visits/', headers=salon['headers'], json={
        'client_id': salon['client']['id'], 'specialist_id': employee['employee_user_id'],
        'service_id': salon['first']['id'], 'price': 80, 'status': 'completed', 'payment_method': 'cash',
        'date_start': salon['start'].isoformat()}), 'visit')
    salary = _calculate(client, salon, employee['id'])
    [line] = _lines(client, salon['headers'], employee['id'], salary)
    assert line['visit_id'] == visit['id'] and line['marks'] == ['payment_missing']
    assert line['base'] == pytest.approx(80)


def test_only_the_masters_own_services_of_a_shared_visit(client, db, salon):
    first = _employee(client, salon, '3')
    second = _employee(client, salon, '4')
    visit = _ok(client.post('/visits/', headers=salon['headers'], json=_chain_body(salon,
        specialist_id=first['employee_user_id'], status='completed', payment_method='cash', items=[
            {'service_id': salon['first']['id'], 'specialist_id': first['employee_user_id']},
            {'service_id': salon['second']['id'], 'specialist_id': second['employee_user_id']},
        ])), 'chain')
    salary = _calculate(client, salon, second['id'])
    [line] = _lines(client, salon['headers'], second['id'], salary)
    assert line['service_id'] == salon['second']['id']
    assert line['visit_item_id'] == visit['items'][1]['id']
    assert line['price'] == pytest.approx(visit['items'][1]['price'])


def test_a_rule_shows_its_own_value_per_line(client, db, salon):
    _ok(client.put(f"/services/{salon['first']['id']}", headers=salon['headers'], json={'category': 'Hair'}), 'category')
    employee = _employee(client, salon, '5')
    _on_rule(client, salon, employee, currency=_currency(client, salon), overrides=[
        {'category': 'Hair', 'kind': 'fixed', 'value': 12}])
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    [line] = _lines(client, salon['headers'], employee['id'], salary)
    assert line['kind'] == 'fixed' and line['value'] == pytest.approx(12) and line['amount'] == pytest.approx(12)


def test_a_recount_writes_the_lines_again(client, db, salon):
    employee = _employee(client, salon, '6')
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    assert len(_lines(client, salon['headers'], employee['id'], salary)) == 1
    _paid_visit(client, db, salon, employee, hours=2)
    again = _calculate(client, salon, employee['id'])
    assert len(_lines(client, salon['headers'], employee['id'], again)) == 2


def test_the_master_reads_own_lines_and_not_a_colleagues(client, db, salon, headers_for):
    from app.db.models.user import User
    employee = _employee(client, salon, '7')
    colleague = _employee(client, salon, '8')
    _paid_visit(client, db, salon, employee)
    _paid_visit(client, db, salon, colleague, hours=2)
    own = _calculate(client, salon, employee['id'])
    theirs = _calculate(client, salon, colleague['id'])
    staff = headers_for(db.get(User, employee['employee_user_id']))
    assert len(_lines(client, staff, employee['id'], own)) == 1
    assert client.get(f"/employees/{colleague['id']}/salary/{theirs['id']}/lines", headers=staff).status_code in (403, 404)
    assert client.get(f"/employees/{employee['id']}/salary/{theirs['id']}/lines", headers=staff).status_code == 404
