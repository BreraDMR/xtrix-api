"""R1 (I4, F1; Damir's decision 22.12): the master's part of product sales is a salon payroll setting, 0 % by
default. A sale counts for one master (given, or the visit's master, or the staff member who sold it); payroll adds
the part of that master's sales in the period as one adjustment line of type "product_sales"."""
from datetime import timedelta, timezone
from decimal import Decimal

import pytest

from app.db.models.stock import ProductSale
from app.db.models.user import User
from tests.test_multi_service import _ok
from tests.test_payroll_materials import _calculate, _employee, _paid_visit, _product

pytest_plugins = ["tests.test_multi_service"]


def _settings(client, salon, **changes):
    return _ok(client.put('/businesses/me/payroll-settings', headers=salon['headers'], json=changes), 'settings')


def _sell(client, db, salon, product, headers=None, when=None, **fields):
    sale = _ok(client.post('/stock/sales', headers=headers or salon['headers'], json={
        'product_id': product['id'], 'quantity': 2, 'payment_method': 'card', **fields}), 'sale')
    row = db.get(ProductSale, sale['id'])
    row.sold_at = (when or salon['start']).astimezone(timezone.utc).replace(tzinfo=None)
    db.commit()
    return sale


def _sales_lines(client, salon, employee_id, salary):
    rows = _ok(client.get(f"/employees/{employee_id}/salary/{salary['id']}/adjustments",
                          headers=salon['headers']), 'adjustments')
    return [row for row in rows if row['type'] == 'product_sales']


def test_sales_are_not_paid_by_default(client, db, salon):
    settings = _ok(client.get('/businesses/me/payroll-settings', headers=salon['headers']), 'settings')
    assert settings['sales_share'] == 0.0
    employee = _employee(client, salon, '1')
    _paid_visit(client, db, salon, employee)
    _sell(client, db, salon, _product(client, salon, 250), specialist_id=employee['employee_user_id'])
    salary = _calculate(client, salon, employee['id'])
    assert salary['total_with_adjustments'] == pytest.approx(50)
    assert _sales_lines(client, salon, employee['id'], salary) == []
    assert salary['salary_period']['sales_share'] == 0.0


def test_the_masters_part_of_their_sales_is_a_separate_line(client, db, salon):
    _settings(client, salon, sales_share=10)
    employee = _employee(client, salon, '2')
    _paid_visit(client, db, salon, employee)
    product = _product(client, salon, 250)
    _sell(client, db, salon, product, specialist_id=employee['employee_user_id'])                 # 500
    _sell(client, db, salon, product, specialist_id=employee['employee_user_id'], quantity=1,
          unit_price='99.95')                                                                       # 99.95
    salary = _calculate(client, salon, employee['id'])
    assert salary['commission_amount'] == pytest.approx(50)   # a sale is not service revenue
    [line] = _sales_lines(client, salon, employee['id'], salary)
    assert Decimal(str(line['amount'])) == Decimal('60.00')   # 10 % of 599.95, rounded once
    assert salary['total_with_adjustments'] == pytest.approx(110)
    again = _calculate(client, salon, employee['id'])
    assert len(_sales_lines(client, salon, employee['id'], again)) == 1
    assert again['total_with_adjustments'] == pytest.approx(110)


def test_only_the_masters_live_sales_in_the_period_count(client, db, salon):
    _settings(client, salon, sales_share=50)
    employee = _employee(client, salon, '3')
    other = _employee(client, salon, '4')
    _paid_visit(client, db, salon, employee)
    product = _product(client, salon, 10)
    _sell(client, db, salon, product, specialist_id=employee['employee_user_id'])                  # counts: 20
    _sell(client, db, salon, product, specialist_id=other['employee_user_id'])                     # another master
    _sell(client, db, salon, product, specialist_id=employee['employee_user_id'],
          when=salon['start'] + timedelta(days=3))                                                  # after the period
    _sell(client, db, salon, product)                                                               # the owner's
    voided = _sell(client, db, salon, product, specialist_id=employee['employee_user_id'])
    _ok(client.post(f"/stock/sales/{voided['id']}/void", headers=salon['headers'], json={'reason': 'Returned'}),
        'void')
    salary = _calculate(client, salon, employee['id'])
    [line] = _sales_lines(client, salon, employee['id'], salary)
    assert line['amount'] == pytest.approx(10)


def test_a_voided_sale_leaves_the_salary_on_recount(client, db, salon):
    _settings(client, salon, sales_share=10)
    employee = _employee(client, salon, '5')
    _paid_visit(client, db, salon, employee)
    sale = _sell(client, db, salon, _product(client, salon, 250), specialist_id=employee['employee_user_id'])
    assert _calculate(client, salon, employee['id'])['total_with_adjustments'] == pytest.approx(100)
    _ok(client.post(f"/stock/sales/{sale['id']}/void", headers=salon['headers'], json={'reason': 'Returned'}),
        'void')
    salary = _calculate(client, salon, employee['id'])
    assert salary['total_with_adjustments'] == pytest.approx(50)
    assert _sales_lines(client, salon, employee['id'], salary) == []


def test_who_a_sale_counts_for(client, db, salon, headers_for):
    employee = _employee(client, salon, '6')
    visit = _paid_visit(client, db, salon, employee)
    product = _product(client, salon, 10)
    assert _sell(client, db, salon, product)['specialist_id'] is None
    assert _sell(client, db, salon, product, visit_id=visit['id'])['specialist_id'] == employee['employee_user_id']
    staff = headers_for(db.get(User, employee['employee_user_id']))
    assert _sell(client, db, salon, product, headers=staff)['specialist_id'] == employee['employee_user_id']
    stranger = client.post('/stock/sales', headers=salon['headers'], json={
        'product_id': product['id'], 'quantity': 1, 'payment_method': 'cash', 'specialist_id': salon['owner'].id + 10**6})
    assert stranger.status_code == 404


def test_a_saved_period_keeps_its_sales_part(client, db, salon):
    _settings(client, salon, sales_share=10)
    employee = _employee(client, salon, '7')
    _paid_visit(client, db, salon, employee)
    _sell(client, db, salon, _product(client, salon, 250), specialist_id=employee['employee_user_id'])
    first = _calculate(client, salon, employee['id'])
    assert first['salary_period']['sales_share'] == 10.0
    _settings(client, salon, sales_share=0)
    assert _calculate(client, salon, employee['id'])['total_with_adjustments'] == pytest.approx(100)


def test_a_sale_in_another_currency_is_left_out_and_flagged(client, db, salon):
    _settings(client, salon, sales_share=10)
    employee = _employee(client, salon, '8')
    _paid_visit(client, db, salon, employee)
    sale = _sell(client, db, salon, _product(client, salon, 250), specialist_id=employee['employee_user_id'])
    row = db.get(ProductSale, sale['id'])
    row.currency = 'EUR' if row.currency != 'EUR' else 'CZK'
    db.commit()
    salary = _calculate(client, salon, employee['id'])
    assert _sales_lines(client, salon, employee['id'], salary) == []
    assert salary['warnings']['sales_currency'] == [sale['id']]


def test_the_sales_part_is_checked(client, db, salon):
    for bad in ({'sales_share': 101}, {'sales_share': -1}, {'sales_share': None}):
        assert client.put('/businesses/me/payroll-settings', headers=salon['headers'], json=bad).status_code == 422
    assert _settings(client, salon, sales_share=12.5)['sales_share'] == 12.5
