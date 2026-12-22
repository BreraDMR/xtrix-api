"""F1.1: tips (Damir's decision 06.12) - a visit field "tip: yes/no with an amount", switched on in the salon's
payroll settings (off by default, then the field is refused); the master's part of a tip is a salon setting.
A tip goes to the masters of the visit by their share of its services, as one adjustment line of type "tips"."""
import pytest

from app.db.models.visit import Visit
from tests.test_multi_service import _chain_body, _ok
from tests.test_payroll_materials import _calculate, _employee, _paid_visit

pytest_plugins = ["tests.test_multi_service"]

DEFAULTS = {'materials_mode': 'none', 'tips_enabled': False, 'tips_share': 100.0, 'sales_share': 0.0}


def _settings(client, salon, **changes):
    return _ok(client.put('/businesses/me/payroll-settings', headers=salon['headers'], json=changes), 'settings')


def _tip(client, salon, visit, value):
    return client.put(f"/visits/{visit['id']}/tip", headers=salon['headers'], json={'amount': value})


def _tips(client, salon, employee_id, salary):
    rows = _ok(client.get(f"/employees/{employee_id}/salary/{salary['id']}/adjustments",
                          headers=salon['headers']), 'adjustments')
    return [row for row in rows if row['type'] == 'tips']


def test_tips_are_off_by_default_and_the_field_is_refused(client, db, salon):
    assert _ok(client.get('/businesses/me/payroll-settings', headers=salon['headers']), 'settings') == DEFAULTS
    employee = _employee(client, salon, '1')
    visit = _paid_visit(client, db, salon, employee)
    refused = _tip(client, salon, visit, 20)
    assert refused.status_code == 409
    assert refused.json()['error']['detail']['code'] == 'tips_disabled'
    assert db.get(Visit, visit['id']).tip_amount is None


def test_a_settings_change_keeps_what_was_not_sent(client, db, salon):
    assert _settings(client, salon, materials_mode='full') == {**DEFAULTS, 'materials_mode': 'full'}
    assert _settings(client, salon, tips_enabled=True, tips_share=40) == {
        'materials_mode': 'full', 'tips_enabled': True, 'tips_share': 40.0, 'sales_share': 0.0}
    for bad in ({'tips_share': 101}, {'tips_share': -1}, {'tips_enabled': None}):
        assert client.put('/businesses/me/payroll-settings', headers=salon['headers'], json=bad).status_code == 422


def test_a_tip_is_stored_in_the_visit_currency_and_can_be_removed(client, db, salon):
    _settings(client, salon, tips_enabled=True)
    employee = _employee(client, salon, '2')
    visit = _paid_visit(client, db, salon, employee)
    currency = db.get(Visit, visit['id']).currency_snapshot
    assert _ok(_tip(client, salon, visit, 20), 'tip') == {'visit_id': visit['id'], 'amount': 20.0, 'currency': currency}
    assert _ok(client.get(f"/visits/{visit['id']}/tip", headers=salon['headers']), 'tip')['amount'] == 20.0
    assert _ok(_tip(client, salon, visit, None), 'no tip')['amount'] is None
    assert db.get(Visit, visit['id']).tip_amount is None
    assert _tip(client, salon, visit, -5).status_code == 422


@pytest.mark.parametrize('share, added', [(100, 20), (50, 10)])
def test_the_masters_part_of_the_tip_is_added_to_the_salary(client, db, salon, share, added):
    _settings(client, salon, tips_enabled=True, tips_share=share)
    employee = _employee(client, salon, '3')
    visit = _paid_visit(client, db, salon, employee)
    _ok(_tip(client, salon, visit, 20), 'tip')
    salary = _calculate(client, salon, employee['id'])
    assert salary['commission_amount'] == pytest.approx(50)  # the tip is not revenue
    assert salary['total_with_adjustments'] == pytest.approx(50 + added)
    [row] = _tips(client, salon, employee['id'], salary)
    assert row['amount'] == pytest.approx(added)
    again = _calculate(client, salon, employee['id'])
    assert len(_tips(client, salon, employee['id'], again)) == 1
    assert again['total_with_adjustments'] == pytest.approx(50 + added)


def test_a_removed_tip_leaves_the_salary_on_recount(client, db, salon):
    _settings(client, salon, tips_enabled=True)
    employee = _employee(client, salon, '4')
    visit = _paid_visit(client, db, salon, employee)
    _ok(_tip(client, salon, visit, 20), 'tip')
    assert _calculate(client, salon, employee['id'])['total_with_adjustments'] == pytest.approx(70)
    _ok(_tip(client, salon, visit, None), 'no tip')
    salary = _calculate(client, salon, employee['id'])
    assert salary['total_with_adjustments'] == pytest.approx(50)
    assert _tips(client, salon, employee['id'], salary) == []


def test_the_tip_of_a_shared_visit_follows_each_masters_services(client, db, salon):
    _settings(client, salon, tips_enabled=True)
    first = _employee(client, salon, '5')
    second = _employee(client, salon, '6')
    visit = _ok(client.post('/visits/', headers=salon['headers'], json=_chain_body(salon,
        specialist_id=first['employee_user_id'], status='completed', payment_method='cash', items=[
            {'service_id': salon['first']['id'], 'specialist_id': first['employee_user_id']},
            {'service_id': salon['second']['id'], 'specialist_id': second['employee_user_id']},
        ])), 'chain')
    total = sum(item['price'] for item in visit['items'])
    _ok(_tip(client, salon, visit, 30), 'tip')
    first_tip = _tips(client, salon, first['id'], _calculate(client, salon, first['id']))[0]['amount']
    second_tip = _tips(client, salon, second['id'], _calculate(client, salon, second['id']))[0]['amount']
    assert first_tip == pytest.approx(round(30 * visit['items'][0]['price'] / total, 2))
    assert first_tip + second_tip == pytest.approx(30)


def test_a_saved_period_keeps_its_tips_rule(client, db, salon):
    _settings(client, salon, tips_enabled=True, tips_share=50)
    employee = _employee(client, salon, '7')
    visit = _paid_visit(client, db, salon, employee)
    _ok(_tip(client, salon, visit, 20), 'tip')
    first = _calculate(client, salon, employee['id'])
    assert first['salary_period']['tips_share'] == 50.0
    _settings(client, salon, tips_share=100)
    assert _calculate(client, salon, employee['id'])['total_with_adjustments'] == pytest.approx(60)


def test_a_period_counted_with_tips_off_counts_no_tips(client, db, salon):
    employee = _employee(client, salon, '8')
    visit = _paid_visit(client, db, salon, employee)
    first = _calculate(client, salon, employee['id'])
    assert first['salary_period']['tips_share'] is None
    _settings(client, salon, tips_enabled=True)
    _ok(_tip(client, salon, visit, 20), 'tip')
    assert _calculate(client, salon, employee['id'])['total_with_adjustments'] == pytest.approx(50)


def test_staff_without_finance_rights_cannot_touch_tips(client, db, salon, headers_for):
    from app.db.models.user import User
    _settings(client, salon, tips_enabled=True)
    employee = _employee(client, salon, '9')
    visit = _paid_visit(client, db, salon, employee)
    staff = headers_for(db.get(User, employee['employee_user_id']))
    assert client.put(f"/visits/{visit['id']}/tip", headers=staff, json={'amount': 5}).status_code == 403
    assert client.get(f"/visits/{visit['id']}/tip", headers=staff).status_code == 403
    assert client.put('/businesses/me/payroll-settings', headers=staff, json={'tips_enabled': False}).status_code == 403
