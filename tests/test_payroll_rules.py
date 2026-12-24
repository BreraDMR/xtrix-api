"""F1.2a: payroll rules and schemes as in Altegio (Damir's decision 06.12): a rule pays a percent or a fixed sum
per service by default, with own values for service categories and single services, plus a base salary;
a normal scheme carries one rule; an employee is put on a scheme from a date. A period is counted by the
scheme in effect at its start and keeps a snapshot of the rule; without a scheme - the employee's percent + base."""
from datetime import timedelta

import pytest

from tests.test_multi_service import _chain_body, _ok
from tests.test_payroll_materials import _calculate, _employee, _paid_visit, _period

pytest_plugins = ["tests.test_multi_service"]


def _currency(client, salon):
    return _ok(client.get('/businesses/me', headers=salon['headers']), 'business')['currency']


def _rule(client, salon, **definition):
    body = {'name': definition.pop('name', 'Rule'), 'currency': definition.pop('currency', None),
            'definition': {'services': {'kind': 'percent', 'value': 30}, **definition}}
    return client.post('/payroll/rules', headers=salon['headers'], json=body)


def _scheme(client, salon, rule):
    return _ok(client.post('/payroll/schemes', headers=salon['headers'], json={
        'name': f"Scheme {rule['id']}", 'kind': 'normal', 'rule_id': rule['id']}), 'scheme')


def _assign(client, salon, employee, scheme, valid_from):
    return client.post(f"/employees/{employee['id']}/payroll-schemes", headers=salon['headers'],
                       json={'scheme_id': scheme['id'], 'valid_from': valid_from.isoformat()})


def _on_rule(client, salon, employee, **definition):
    rule = _ok(_rule(client, salon, **definition), 'rule')
    scheme = _scheme(client, salon, rule)
    _ok(_assign(client, salon, employee, scheme, salon['start'] - timedelta(days=10)), 'assignment')
    return rule, scheme


def test_a_rule_is_validated(client, db, salon):
    assert _rule(client, salon, services={'kind': 'percent', 'value': 101}).status_code == 422
    assert _rule(client, salon, services={'kind': 'fixed', 'value': 10}).status_code == 422  # a sum needs a currency
    assert _rule(client, salon, base_salary=100).status_code == 422
    assert _rule(client, salon, overrides=[{'kind': 'percent', 'value': 10}]).status_code == 422  # for what?
    assert _rule(client, salon, overrides=[{'category': 'Hair', 'service_id': salon['first']['id'],
                                            'kind': 'percent', 'value': 10}]).status_code == 422
    foreign = 999999
    assert _rule(client, salon, overrides=[{'service_id': foreign, 'kind': 'percent', 'value': 10}]).status_code == 422
    made = _ok(_rule(client, salon, name='Masters', currency=_currency(client, salon), base_salary=500,
                     overrides=[{'category': 'Hair', 'kind': 'fixed', 'value': 15}]), 'rule')
    assert made['name'] == 'Masters' and made['definition']['overrides'][0]['category'] == 'Hair'
    listed = _ok(client.get('/payroll/rules', headers=salon['headers']), 'rules')
    assert [rule['id'] for rule in listed] == [made['id']]


def test_without_a_scheme_the_employee_percent_still_counts(client, db, salon):
    employee = _employee(client, salon, '1')
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    assert salary['commission_amount'] == pytest.approx(50)
    assert salary['salary_period']['scheme_id'] is None
    assert salary['salary_period']['rule_snapshot'] is None


def test_the_rules_default_percent_replaces_the_employee_percent(client, db, salon):
    employee = _employee(client, salon, '2')
    rule, scheme = _on_rule(client, salon, employee)
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    assert salary['commission_amount'] == pytest.approx(30)
    assert salary['total_with_adjustments'] == pytest.approx(30)
    assert salary['salary_period']['scheme_id'] == scheme['id']
    assert salary['salary_period']['rule_snapshot']['rule_id'] == rule['id']


def test_category_and_service_values_win_over_the_default(client, db, salon):
    _ok(client.put(f"/services/{salon['first']['id']}", headers=salon['headers'], json={'category': 'Hair'}), 'category')
    employee = _employee(client, salon, '3')
    currency = _currency(client, salon)
    _on_rule(client, salon, employee, currency=currency, overrides=[
        {'category': 'Hair', 'kind': 'percent', 'value': 40},
        {'service_id': salon['second']['id'], 'kind': 'fixed', 'value': 7},
    ])
    visit = _ok(client.post('/visits/', headers=salon['headers'], json=_chain_body(salon,
        specialist_id=employee['employee_user_id'], status='completed', payment_method='cash', items=[
            {'service_id': salon['first']['id'], 'specialist_id': employee['employee_user_id']},
            {'service_id': salon['second']['id'], 'specialist_id': employee['employee_user_id']},
        ])), 'chain')
    first_price = visit['items'][0]['price']
    salary = _calculate(client, salon, employee['id'])
    assert salary['commission_amount'] == pytest.approx(round(first_price * 0.4 + 7, 2))


def test_a_service_value_wins_over_its_category(client, db, salon):
    _ok(client.put(f"/services/{salon['first']['id']}", headers=salon['headers'], json={'category': 'Hair'}), 'category')
    employee = _employee(client, salon, '4')
    _on_rule(client, salon, employee, overrides=[
        {'category': 'Hair', 'kind': 'percent', 'value': 40},
        {'service_id': salon['first']['id'], 'kind': 'percent', 'value': 10},
    ])
    _paid_visit(client, db, salon, employee)  # the first service, paid 100
    assert _calculate(client, salon, employee['id'])['commission_amount'] == pytest.approx(10)


def test_the_rules_base_salary_is_paid_in_its_currency(client, db, salon):
    employee = _employee(client, salon, '5')
    _on_rule(client, salon, employee, currency=_currency(client, salon), base_salary=1000)
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    assert salary['base_salary'] == pytest.approx(1000)
    assert salary['total_salary'] == pytest.approx(1030)


def test_a_saved_period_keeps_its_rule(client, db, salon):
    employee = _employee(client, salon, '6')
    rule, _ = _on_rule(client, salon, employee)
    _paid_visit(client, db, salon, employee)
    assert _calculate(client, salon, employee['id'])['commission_amount'] == pytest.approx(30)
    _ok(client.put(f"/payroll/rules/{rule['id']}", headers=salon['headers'], json={
        'name': 'Rule', 'currency': None, 'definition': {'services': {'kind': 'percent', 'value': 60}}}), 'edit')
    assert _calculate(client, salon, employee['id'])['commission_amount'] == pytest.approx(30)


def test_a_scheme_starting_inside_the_period_asks_to_split_it(client, db, salon):
    employee = _employee(client, salon, '7')
    rule = _ok(_rule(client, salon), 'rule')
    _ok(_assign(client, salon, employee, _scheme(client, salon, rule), salon['start']), 'assignment')
    _paid_visit(client, db, salon, employee)
    refused = client.post(f"/employees/{employee['id']}/salary/calculate", headers=salon['headers'], json=_period(salon))
    assert refused.status_code == 400
    assert refused.json()['error']['detail']['reason'] == 'payroll_scheme_changed_in_period'


def test_a_scheme_from_a_later_date_leaves_the_period_alone(client, db, salon):
    employee = _employee(client, salon, '8')
    rule = _ok(_rule(client, salon), 'rule')
    _ok(_assign(client, salon, employee, _scheme(client, salon, rule), salon['start'] + timedelta(days=5)), 'assignment')
    _paid_visit(client, db, salon, employee)
    assert _calculate(client, salon, employee['id'])['commission_amount'] == pytest.approx(50)
    listed = _ok(client.get(f"/employees/{employee['id']}/payroll-schemes", headers=salon['headers']), 'assignments')
    assert len(listed) == 1


def test_a_used_assignment_cannot_be_removed(client, db, salon):
    employee = _employee(client, salon, '9')
    _, scheme = _on_rule(client, salon, employee)
    [assignment] = _ok(client.get(f"/employees/{employee['id']}/payroll-schemes", headers=salon['headers']), 'list')
    _paid_visit(client, db, salon, employee)
    _calculate(client, salon, employee['id'])
    refused = client.delete(f"/employees/{employee['id']}/payroll-schemes/{assignment['id']}", headers=salon['headers'])
    assert refused.status_code == 409


def test_a_rule_in_use_cannot_be_archived_and_others_can(client, db, salon):
    employee = _employee(client, salon, '10')
    rule, _ = _on_rule(client, salon, employee)
    assert client.delete(f"/payroll/rules/{rule['id']}", headers=salon['headers']).status_code == 409
    spare = _ok(_rule(client, salon, name='Spare'), 'rule')
    assert client.delete(f"/payroll/rules/{spare['id']}", headers=salon['headers']).status_code in (200, 204)
    assert [r['id'] for r in _ok(client.get('/payroll/rules', headers=salon['headers']), 'rules')] == [rule['id']]


def test_staff_and_other_salons_cannot_touch_rules(client, db, salon, make_user, headers_for):
    from app.db.models.user import User
    employee = _employee(client, salon, '11')
    staff = headers_for(db.get(User, employee['employee_user_id']))
    assert client.get('/payroll/rules', headers=staff).status_code == 403
    assert client.post('/payroll/rules', headers=staff, json={
        'name': 'X', 'definition': {'services': {'kind': 'percent', 'value': 1}}}).status_code == 403
    rule = _ok(_rule(client, salon), 'rule')
    other = make_user('business_owner', full_name='Other Owner', email='other.payroll@example.com')
    other_headers = headers_for(other)
    _ok(client.post('/businesses/', json={'name': 'Other', 'business_type': 'salon', 'timezone': 'Europe/Prague'},
                    headers=other_headers), 'other salon')
    assert client.put(f"/payroll/rules/{rule['id']}", headers=other_headers, json={
        'name': 'Mine', 'definition': {'services': {'kind': 'percent', 'value': 1}}}).status_code == 404
    assert client.post('/payroll/schemes', headers=other_headers, json={
        'name': 'Stolen', 'kind': 'normal', 'rule_id': rule['id']}).status_code == 404
    assert client.get('/payroll/rules', headers=other_headers).json() == []


def test_the_rollback_refuses_while_a_period_is_counted_by_a_rule(client, db, salon):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    employee = _employee(client, salon, '12')
    _on_rule(client, salon, employee)
    _paid_visit(client, db, salon, employee)
    _calculate(client, salon, employee['id'])
    db.rollback()  # end the session's read, or the rollback's DDL waits on its lock
    config = Config('alembic.ini')
    try:
        with pytest.raises(DBAPIError):
            command.downgrade(config, '0119_payroll_tips')
        with db.get_bind().connect() as conn:
            assert conn.execute(text('SELECT version_num FROM alembic_version')).scalar_one() == '0168_client_preferred_channel'
    finally:
        db.rollback()
        command.upgrade(config, 'head')
