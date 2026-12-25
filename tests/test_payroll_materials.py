"""F1.1: products carry a currency; payroll deducts materials by the salon's setting, as Altegio does:
none (default), 100 % of the cost, or the cost times the master's commission rate."""
from datetime import timedelta

import pytest

from app.db.models.visit import Visit
from tests import test_multi_service
from tests.test_multi_service import _chain_body, _ok

salon = test_multi_service.salon


def _period(salon):
    return {'period_start': (salon['start'] - timedelta(days=1)).isoformat(),
            'period_end': (salon['start'] + timedelta(days=1)).isoformat()}


def _calculate(client, salon, employee_id):
    return _ok(client.post(f'/employees/{employee_id}/salary/calculate', headers=salon['headers'],
                           json=_period(salon)), 'salary')


def _employee(client, salon, suffix):
    return _ok(client.post('/employees/create-with-user', headers=salon['headers'], json={
        'full_name': f'Materials {suffix}', 'email': f'materials.{suffix}@example.com',
        'phone': f'+42070300300{suffix}', 'commission_percentage': 50, 'base_salary': 0,
    }), 'employee')


def _business_id(client, salon):
    return _ok(client.get('/businesses/me', headers=salon['headers']), 'business')['id']


def _product(client, salon, price, **extra):
    return _ok(client.post('/products/', headers=salon['headers'], json={
        'business_id': _business_id(client, salon), 'name': f'Gel {price}', 'quantity': 100,
        'price_per_unit': price, **extra}), 'product')


def _paid_visit(client, db, salon, employee, price=100, hours=0):
    visit = _ok(client.post('/visits/', headers=salon['headers'], json={
        'client_id': salon['client']['id'], 'specialist_id': employee['employee_user_id'],
        'service_id': salon['first']['id'], 'price': price, 'status': 'completed', 'payment_method': 'cash',
        'date_start': (salon['start'] + timedelta(hours=hours)).isoformat()}), 'visit')
    currency = db.get(Visit, visit['id']).currency_snapshot
    _ok(client.post(f"/visits/{visit['id']}/settlement-entries", headers=salon['headers'], json={
        'kind': 'manual_receipt', 'amount': f'{price:.2f}', 'currency': currency,
        'idempotency_key': f"materials-{visit['id']:06d}", 'reason': 'Paid at the desk'}), 'receipt')
    return visit


def _use(client, salon, product, visit, quantity):
    _ok(client.post('/products/usage', headers=salon['headers'], json={
        'product_id': product['id'], 'visit_id': visit['id'], 'quantity': quantity}), 'usage')


def _mode(client, salon, mode):
    return _ok(client.put('/businesses/me/payroll-settings', headers=salon['headers'],
                          json={'materials_mode': mode}), 'payroll settings')


def _materials(client, salon, employee_id, salary):
    rows = _ok(client.get(f"/employees/{employee_id}/salary/{salary['id']}/adjustments",
                          headers=salon['headers']), 'adjustments')
    return [row for row in rows if row['type'] == 'materials']


def test_a_product_gets_the_salon_currency_unless_given(client, db, salon):
    salon_currency = _ok(client.get('/businesses/me', headers=salon['headers']), 'business')['currency']
    assert _product(client, salon, 5)['currency'] == salon_currency
    other = 'EUR' if salon_currency != 'EUR' else 'CZK'
    assert _product(client, salon, 6, currency=other)['currency'] == other


def test_materials_are_not_deducted_by_default(client, db, salon):
    assert _ok(client.get('/businesses/me/payroll-settings', headers=salon['headers']), 'settings') == {
        'materials_mode': 'none', 'tips_enabled': False, 'tips_share': 100.0, 'sales_share': 0.0}
    employee = _employee(client, salon, '1')
    visit = _paid_visit(client, db, salon, employee)
    _use(client, salon, _product(client, salon, 5), visit, 2)
    salary = _calculate(client, salon, employee['id'])
    assert salary['total_with_adjustments'] == pytest.approx(50)
    assert _materials(client, salon, employee['id'], salary) == []


@pytest.mark.parametrize('mode, deducted', [('full', 10), ('commission', 5)])
def test_materials_come_off_the_salary_by_the_setting(client, db, salon, mode, deducted):
    _mode(client, salon, mode)
    employee = _employee(client, salon, '2')
    visit = _paid_visit(client, db, salon, employee)
    _use(client, salon, _product(client, salon, 5), visit, 2)
    salary = _calculate(client, salon, employee['id'])
    assert salary['commission_amount'] == pytest.approx(50)
    assert salary['total_with_adjustments'] == pytest.approx(50 - deducted)
    [row] = _materials(client, salon, employee['id'], salary)
    assert row['amount'] == pytest.approx(-deducted)
    # recalculating replaces the line, it does not add another one
    again = _calculate(client, salon, employee['id'])
    assert len(_materials(client, salon, employee['id'], again)) == 1
    assert again['total_with_adjustments'] == pytest.approx(50 - deducted)


def test_materials_of_a_shared_visit_follow_each_masters_services(client, db, salon):
    _mode(client, salon, 'full')
    first = _employee(client, salon, '3')
    second = _employee(client, salon, '4')
    visit = _ok(client.post('/visits/', headers=salon['headers'], json=_chain_body(salon,
        specialist_id=first['employee_user_id'], status='completed', payment_method='cash', items=[
            {'service_id': salon['first']['id'], 'specialist_id': first['employee_user_id']},
            {'service_id': salon['second']['id'], 'specialist_id': second['employee_user_id']},
        ])), 'chain')
    total = sum(item['price'] for item in visit['items'])
    _use(client, salon, _product(client, salon, 10), visit, 1)
    first_cut = -_materials(client, salon, first['id'], _calculate(client, salon, first['id']))[0]['amount']
    second_cut = -_materials(client, salon, second['id'], _calculate(client, salon, second['id']))[0]['amount']
    assert first_cut == pytest.approx(round(10 * visit['items'][0]['price'] / total, 2))
    assert first_cut + second_cut == pytest.approx(10)


def test_a_product_in_another_currency_is_left_out_and_flagged(client, db, salon):
    _mode(client, salon, 'full')
    employee = _employee(client, salon, '5')
    visit = _paid_visit(client, db, salon, employee)
    other = 'EUR' if db.get(Visit, visit['id']).currency_snapshot != 'EUR' else 'CZK'
    _use(client, salon, _product(client, salon, 5, currency=other), visit, 2)
    salary = _calculate(client, salon, employee['id'])
    assert _materials(client, salon, employee['id'], salary) == []
    assert salary['warnings']['materials_currency'] == [visit['id']]


def test_the_deduction_never_takes_the_salary_below_zero(client, db, salon):
    _mode(client, salon, 'full')
    employee = _employee(client, salon, '6')
    visit = _paid_visit(client, db, salon, employee, price=20)
    _use(client, salon, _product(client, salon, 50), visit, 1)
    salary = _calculate(client, salon, employee['id'])
    assert salary['total_with_adjustments'] == pytest.approx(0)


def test_a_saved_period_keeps_its_materials_rule(client, db, salon):
    _mode(client, salon, 'full')
    employee = _employee(client, salon, '7')
    visit = _paid_visit(client, db, salon, employee)
    _use(client, salon, _product(client, salon, 5), visit, 2)
    first = _calculate(client, salon, employee['id'])
    assert first['salary_period']['materials_mode'] == 'full'
    _mode(client, salon, 'none')
    again = _calculate(client, salon, employee['id'])
    assert again['total_with_adjustments'] == pytest.approx(40)


def test_only_the_owner_changes_the_payroll_settings(client, db, salon, headers_for):
    from app.db.models.user import User
    employee = _employee(client, salon, '8')
    staff = headers_for(db.get(User, employee['employee_user_id']))
    assert client.put('/businesses/me/payroll-settings', json={'materials_mode': 'full'},
                      headers=staff).status_code == 403
    assert client.put('/businesses/me/payroll-settings', json={'materials_mode': 'half'},
                      headers=salon['headers']).status_code == 422
    assert _ok(client.get('/businesses/me/payroll-settings', headers=salon['headers']), 'settings') == {
        'materials_mode': 'none', 'tips_enabled': False, 'tips_share': 100.0, 'sales_share': 0.0}
