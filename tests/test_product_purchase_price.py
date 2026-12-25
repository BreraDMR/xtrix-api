"""XT-1200: a product has a purchase price; the materials cost counts by it, by the sale price where it is not set."""
import pytest

from app.api.core.expense_reports import materials_cost
from tests import test_multi_service
from tests.test_multi_service import _ok
from tests.test_payroll_materials import _business_id, _calculate, _employee, _materials, _mode, _paid_visit, _product, _use

# taken by name: as a plugin it can lose to another module's "salon", depending on what runs in the same process
salon = test_multi_service.salon


def test_the_product_keeps_its_purchase_price(client, db, salon):
    product = _product(client, salon, 50, purchase_price=20)
    assert product['purchase_price'] == pytest.approx(20)
    changed = _ok(client.put(f"/products/{product['id']}", headers=salon['headers'], json={'purchase_price': 22.5}), 'update')
    assert changed['purchase_price'] == pytest.approx(22.5)
    assert changed['price_per_unit'] == pytest.approx(50)
    assert _product(client, salon, 7)['purchase_price'] is None


def test_materials_come_off_the_salary_at_the_purchase_price(client, db, salon):
    _mode(client, salon, 'full')
    employee = _employee(client, salon, '7')
    visit = _paid_visit(client, db, salon, employee)
    _use(client, salon, _product(client, salon, 5, purchase_price=2), visit, 2)
    salary = _calculate(client, salon, employee['id'])
    [row] = _materials(client, salon, employee['id'], salary)
    assert row['amount'] == pytest.approx(-4)


def test_the_report_counts_materials_at_the_purchase_price(client, db, salon):
    employee = _employee(client, salon, '8')
    visit = _paid_visit(client, db, salon, employee)
    _use(client, salon, _product(client, salon, 5, purchase_price=2), visit, 2)
    _use(client, salon, _product(client, salon, 3), visit, 1)
    [total] = materials_cost(db, _business_id(client, salon))
    assert total['amount'] == pytest.approx(2 * 2 + 3)


def test_a_purchase_with_a_cost_sets_the_purchase_price(client, db, salon):
    product = _product(client, salon, 50)
    _ok(client.post('/stock/receipts', headers=salon['headers'],
                    json={'product_id': product['id'], 'quantity': 3, 'unit_cost': '18.40'}), 'receipt')
    assert _ok(client.get(f"/products/{product['id']}", headers=salon['headers']), 'product')['purchase_price'] == pytest.approx(18.4)
