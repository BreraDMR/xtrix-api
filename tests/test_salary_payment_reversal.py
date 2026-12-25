"""XT-1159: a completed salary payment is corrected by reversing it and recording the right one."""
from decimal import Decimal
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.api.crud import crud_salary
from app.db.models.business import Business
from app.db.models.employee import Employee
from app.db.models.expense import Expense
from app.db.models.salary_payment import SalaryPayment
from app.schemas.salary import SalaryPaymentCreate


@pytest.fixture
def setup(db, make_user):
    owner = make_user('business_owner')
    worker = make_user('employee')
    business = Business(name='Reversal business', business_type='salon', currency='CZK')
    db.add(business); db.flush(); owner.business_id = business.id
    employee = Employee(business_owner_id=owner.id, employee_user_id=worker.id, base_salary=100,
        base_salary_exact=Decimal('100.00'), base_salary_currency='CZK', commission_percentage=10)
    db.add(employee); db.commit()
    calc = crud_salary.calculate_salary(db, employee.id, datetime(2026, 1, 1), datetime(2026, 2, 1),
        calculated_by_id=owner.id, currency='CZK')
    paid = crud_salary.create_salary_payment(db, calc.id, SalaryPaymentCreate(
        amount=Decimal('100.00'), payment_date=datetime(2026, 1, 31), status='completed', notes='January'), owner.id)
    return SimpleNamespace(owner=owner, worker=worker, employee=employee, calc=calc, paid=paid)


def url(s, tail=''):
    return f'/employees/{s.employee.id}/salary/{s.calc.id}/payments/{s.paid.id}{tail}'


def test_owner_reverses_a_completed_payment_and_records_the_right_one(db, setup, client, headers_for):
    s = setup; headers = headers_for(s.owner)
    assert db.query(Expense).filter_by(salary_payment_id=s.paid.id).count() == 1
    response = client.post(url(s, '/reverse'), headers=headers, json={'reason': 'Paid the wrong amount'})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['status'] == 'reversed'
    assert 'Paid the wrong amount' in body['notes'] and 'January' in body['notes']
    db.expire_all()
    # the payment stays in the history, its expense is gone and the period is open again
    assert db.get(SalaryPayment, s.paid.id).status == 'reversed'
    assert db.query(Expense).filter_by(salary_payment_id=s.paid.id).count() == 0
    calc = crud_salary.get_salary_calculation(db, s.calc.id)
    assert calc.paid_amount_exact == Decimal('0.00') and calc.payment_status == 'unpaid'
    detail = client.get(f'/employees/{s.employee.id}/salary/{s.calc.id}', headers=headers)
    assert detail.status_code == 200, detail.text
    assert [p['status'] for p in detail.json()['payments']] == ['reversed']
    again = client.post(f'/employees/{s.employee.id}/salary/{s.calc.id}/payments', headers=headers,
        json={'amount': '90.00', 'payment_date': '2026-01-31T12:00:00Z', 'status': 'completed'})
    assert again.status_code == 200, again.text
    db.expire_all()
    assert crud_salary.get_salary_calculation(db, s.calc.id).paid_amount_exact == Decimal('90.00')


def test_reversal_needs_a_reason_and_a_completed_payment(db, setup, client, headers_for):
    s = setup; headers = headers_for(s.owner)
    assert client.post(url(s, '/reverse'), headers=headers, json={'reason': '  '}).status_code == 422
    assert client.post(url(s, '/reverse'), headers=headers, json={'reason': 'Wrong'}).status_code == 200
    second = client.post(url(s, '/reverse'), headers=headers, json={'reason': 'Again'})
    assert second.status_code == 400, second.text
    assert second.json()['error']['detail']['reason'] == 'payroll_payment_not_completed'


def test_an_employee_cannot_reverse_their_own_payment(db, setup, client, headers_for):
    s = setup
    response = client.post(url(s, '/reverse'), headers=headers_for(s.worker), json={'reason': 'Mine'})
    assert response.status_code in (403, 404), response.text
    db.expire_all()
    assert db.get(SalaryPayment, s.paid.id).status == 'completed'


def test_the_guard_message_points_to_the_reversal(db, setup, client, headers_for):
    s = setup
    response = client.put(url(s), headers=headers_for(s.owner), json={'amount': '1.00'})
    assert response.status_code == 400, response.text
    assert 'revers' in response.json()['error']['message'].lower()
