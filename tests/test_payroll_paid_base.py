"""F1.1 (Damir 06.12): payroll base is the payment recorded on the visit; without one, the price after
discounts with a warning on the calculation. Periods saved before keep the old base (price)."""
from datetime import timedelta

import pytest

from app.db.models.salary_period import SalaryPeriod
from app.db.models.visit import Visit
from tests.test_multi_service import _chain_body, _ok

pytest_plugins = ["tests.test_multi_service"]


def _period(salon):
    return {'period_start': (salon['start'] - timedelta(days=1)).isoformat(),
            'period_end': (salon['start'] + timedelta(days=1)).isoformat()}


def _calculate(client, salon, employee_id):
    return _ok(client.post(f'/employees/{employee_id}/salary/calculate', headers=salon['headers'],
                           json=_period(salon)), 'salary')


def _employee(client, salon, suffix):
    return _ok(client.post('/employees/create-with-user', headers=salon['headers'], json={
        'full_name': f'Paid {suffix}', 'email': f'paid.{suffix}@example.com',
        'phone': f'+42070200200{suffix}', 'commission_percentage': 10, 'base_salary': 0,
    }), 'employee')


def _visit(client, salon, employee, price, hours=0):
    return _ok(client.post('/visits/', headers=salon['headers'], json={
        'client_id': salon['client']['id'], 'specialist_id': employee['employee_user_id'],
        'service_id': salon['first']['id'], 'price': price, 'status': 'completed', 'payment_method': 'cash',
        'date_start': (salon['start'] + timedelta(hours=hours)).isoformat()}), 'visit')


def _receipt(client, db, salon, visit, amount, key):
    currency = db.get(Visit, visit['id']).currency_snapshot
    _ok(client.post(f"/visits/{visit['id']}/settlement-entries", headers=salon['headers'], json={
        'kind': 'manual_receipt', 'amount': amount, 'currency': currency, 'idempotency_key': key,
        'reason': 'Paid at the desk'}), 'receipt')


def test_recorded_payment_is_the_base(client, db, salon):
    employee = _employee(client, salon, '1')
    visit = _visit(client, salon, employee, 100)
    _receipt(client, db, salon, visit, '80.00', 'paid-base-0001')
    salary = _calculate(client, salon, employee['id'])
    assert salary['total_revenue'] == pytest.approx(80)
    assert salary['commission_amount'] == pytest.approx(8)
    assert salary['salary_period']['revenue_basis'] == 'paid'
    assert salary['warnings'] == {'payment_missing': [], 'payment_review': [], 'materials_currency': [], 'rule_currency': [], 'sales_currency': []}


def test_more_than_the_price_counts_only_up_to_the_price(client, db, salon):
    employee = _employee(client, salon, '2')
    visit = _visit(client, salon, employee, 50)
    _receipt(client, db, salon, visit, '70.00', 'paid-base-0002')
    assert _calculate(client, salon, employee['id'])['total_revenue'] == pytest.approx(50)


def test_no_amount_recorded_uses_the_price_and_warns(client, db, salon):
    employee = _employee(client, salon, '3')
    paid = _visit(client, salon, employee, 40)
    _receipt(client, db, salon, paid, '40.00', 'paid-base-0003')
    unpaid = _visit(client, salon, employee, 60, hours=2)
    salary = _calculate(client, salon, employee['id'])
    assert salary['total_revenue'] == pytest.approx(100)
    assert salary['warnings']['payment_missing'] == [unpaid['id']]


def test_a_payment_recorded_later_changes_the_recalculation(client, db, salon):
    employee = _employee(client, salon, '4')
    visit = _visit(client, salon, employee, 60)
    assert _calculate(client, salon, employee['id'])['warnings']['payment_missing'] == [visit['id']]
    _receipt(client, db, salon, visit, '45.00', 'paid-base-0004')
    salary = _calculate(client, salon, employee['id'])
    assert salary['total_revenue'] == pytest.approx(45)
    assert salary['warnings']['payment_missing'] == []


def test_a_shared_visit_splits_the_payment_by_each_masters_services(client, db, salon):
    first = _employee(client, salon, '5')
    second = _employee(client, salon, '6')
    visit = _ok(client.post('/visits/', headers=salon['headers'], json=_chain_body(salon,
        specialist_id=first['employee_user_id'], status='completed', payment_method='cash', items=[
            {'service_id': salon['first']['id'], 'specialist_id': first['employee_user_id']},
            {'service_id': salon['second']['id'], 'specialist_id': second['employee_user_id']},
        ])), 'chain')
    total = sum(item['price'] for item in visit['items'])
    first_price = visit['items'][0]['price']
    _receipt(client, db, salon, visit, f'{total / 2:.2f}', 'paid-base-0005')
    first_salary = _calculate(client, salon, first['id'])
    second_salary = _calculate(client, salon, second['id'])
    assert first_salary['total_revenue'] == pytest.approx(round(total / 2 * first_price / total, 2))
    assert first_salary['total_revenue'] + second_salary['total_revenue'] == pytest.approx(round(total / 2, 2))


def test_a_period_saved_with_the_old_base_keeps_it(client, db, salon):
    employee = _employee(client, salon, '7')
    visit = _visit(client, salon, employee, 100)
    _receipt(client, db, salon, visit, '30.00', 'paid-base-0007')
    first = _calculate(client, salon, employee['id'])
    period = db.get(SalaryPeriod, first['salary_period_id'])
    period.revenue_basis = 'price'
    db.commit()
    again = _calculate(client, salon, employee['id'])
    assert again['salary_period']['revenue_basis'] == 'price'
    assert again['total_revenue'] == pytest.approx(100)
