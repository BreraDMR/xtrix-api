"""F1.2b: a planned payroll scheme, as in Altegio: criteria from the hardest to the easiest, each with its rule;
the first one met decides, otherwise the scheme's default rule. A criterion: the period's revenue or number of
services, of the employee or of the whole salon, "above N". Counted over the calculation period, again on every
recount; the calculation says which rule it took."""
from datetime import timedelta

import pytest

from tests.test_multi_service import _ok
from tests.test_payroll_materials import _calculate, _employee, _paid_visit
from tests.test_payroll_rules import _assign, _currency, _rule

pytest_plugins = ["tests.test_multi_service"]


def _percent_rule(client, salon, value):
    return _ok(_rule(client, salon, name=f'{value} %', services={'kind': 'percent', 'value': value}), 'rule')


def _planned(client, salon, default, steps):
    return client.post('/payroll/schemes', headers=salon['headers'], json={
        'name': 'Plan', 'kind': 'planned', 'rule_id': default['id'], 'steps': steps})


def _step(rule, metric='revenue', scope='employee', above=150, currency=None):
    criterion = {'metric': metric, 'scope': scope, 'above': above}
    if currency:
        criterion['currency'] = currency
    return {'rule_id': rule['id'], 'criterion': criterion}


def _on_plan(client, salon, employee, steps, default=30):
    scheme = _ok(_planned(client, salon, _percent_rule(client, salon, default), steps), 'scheme')
    _ok(_assign(client, salon, employee, scheme, salon['start'] - timedelta(days=10)), 'assignment')
    return scheme


def test_a_planned_scheme_is_validated(client, db, salon):
    base = _percent_rule(client, salon, 30)
    high = _percent_rule(client, salon, 40)
    currency = _currency(client, salon)
    assert _planned(client, salon, base, []).status_code == 422  # a plan needs a criterion
    assert _planned(client, salon, base, [_step(high)]).status_code == 422  # revenue needs a currency
    assert _planned(client, salon, base, [_step(high, metric='visits')]).status_code == 422
    assert client.post('/payroll/schemes', headers=salon['headers'], json={
        'name': 'Normal', 'kind': 'normal', 'rule_id': base['id'],
        'steps': [_step(high, currency=currency)]}).status_code == 422  # a normal scheme has no criteria
    missing = _planned(client, salon, base, [{**_step(high, currency=currency), 'rule_id': 999999}])
    assert missing.status_code == 404
    made = _ok(_planned(client, salon, base, [_step(high, currency=currency), _step(high, metric='services', above=3)]),
               'plan')
    assert made['kind'] == 'planned' and len(made['steps']) == 2


@pytest.mark.parametrize('above, percent', [(50, 40), (150, 30)])
def test_the_employees_revenue_picks_the_rule(client, db, salon, above, percent):
    employee = _employee(client, salon, '1')
    high = _percent_rule(client, salon, 40)
    _on_plan(client, salon, employee, [_step(high, above=above, currency=_currency(client, salon))])
    _paid_visit(client, db, salon, employee)  # paid 100
    salary = _calculate(client, salon, employee['id'])
    assert salary['commission_amount'] == pytest.approx(percent)
    applied = salary['rule_applied']
    assert applied['step'] == (0 if percent == 40 else None)
    assert applied['rule_id'] == (high['id'] if percent == 40 else applied['rule_id'])


def test_a_recount_takes_the_rule_the_period_has_reached(client, db, salon):
    employee = _employee(client, salon, '2')
    _on_plan(client, salon, employee, [_step(_percent_rule(client, salon, 40), currency=_currency(client, salon))])
    _paid_visit(client, db, salon, employee)
    assert _calculate(client, salon, employee['id'])['commission_amount'] == pytest.approx(30)
    _paid_visit(client, db, salon, employee, hours=2)
    assert _calculate(client, salon, employee['id'])['commission_amount'] == pytest.approx(80)


def test_the_number_of_services_counts_too(client, db, salon):
    employee = _employee(client, salon, '3')
    _on_plan(client, salon, employee, [_step(_percent_rule(client, salon, 40), metric='services', above=1)])
    _paid_visit(client, db, salon, employee)
    assert _calculate(client, salon, employee['id'])['commission_amount'] == pytest.approx(30)
    _paid_visit(client, db, salon, employee, hours=2)
    assert _calculate(client, salon, employee['id'])['commission_amount'] == pytest.approx(80)


def test_the_salon_scope_counts_everybodys_visits(client, db, salon):
    employee = _employee(client, salon, '4')
    colleague = _employee(client, salon, '5')
    _on_plan(client, salon, employee, [_step(_percent_rule(client, salon, 40), scope='salon',
                                             currency=_currency(client, salon))])
    _paid_visit(client, db, salon, employee)
    assert _calculate(client, salon, employee['id'])['commission_amount'] == pytest.approx(30)
    _paid_visit(client, db, salon, colleague, hours=2)
    assert _calculate(client, salon, employee['id'])['commission_amount'] == pytest.approx(40)


def test_the_first_criterion_met_decides(client, db, salon):
    employee = _employee(client, salon, '6')
    currency = _currency(client, salon)
    _on_plan(client, salon, employee, [
        _step(_percent_rule(client, salon, 50), above=150, currency=currency),
        _step(_percent_rule(client, salon, 40), above=50, currency=currency),
    ])
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    assert salary['commission_amount'] == pytest.approx(40)
    assert salary['rule_applied']['step'] == 1


def test_a_rule_used_in_a_criterion_cannot_be_archived(client, db, salon):
    base = _percent_rule(client, salon, 30)
    high = _percent_rule(client, salon, 40)
    _ok(_planned(client, salon, base, [_step(high, metric='services', above=3)]), 'plan')
    assert client.delete(f"/payroll/rules/{high['id']}", headers=salon['headers']).status_code == 409


def test_a_normal_scheme_says_its_rule_too(client, db, salon):
    employee = _employee(client, salon, '7')
    rule = _percent_rule(client, salon, 30)
    scheme = _ok(client.post('/payroll/schemes', headers=salon['headers'], json={
        'name': 'Plain', 'kind': 'normal', 'rule_id': rule['id']}), 'scheme')
    assert scheme['steps'] == []
    _ok(_assign(client, salon, employee, scheme, salon['start'] - timedelta(days=10)), 'assignment')
    _paid_visit(client, db, salon, employee)
    assert _calculate(client, salon, employee['id'])['rule_applied'] == {
        'rule_id': rule['id'], 'rule_name': '30 %', 'step': None, 'metric': None}
