"""F3a: a payroll calculation is a draft until it is accrued, as Altegio's settlements: "save and accrue" keeps
what was accrued; a later change of the visits shows as discrepancies against a dry recount; recounting an
accrued calculation is explicit and makes it a draft again."""
import pytest

from app.db.models.salary_calculation import SalaryCalculation
from app.db.models.salary_calculation_line import SalaryCalculationLine
from tests.test_multi_service import _ok
from tests.test_payroll_materials import _calculate, _employee, _paid_visit, _period

pytest_plugins = ["tests.test_multi_service"]


def _accrue(client, salon, employee, salary):
    return client.post(f"/employees/{employee['id']}/salary/{salary['id']}/accrue", headers=salon['headers'])


def _discrepancies(client, salon, employee, salary):
    return _ok(client.get(f"/employees/{employee['id']}/salary/{salary['id']}/discrepancies",
                          headers=salon['headers']), 'discrepancies')


def test_a_calculation_starts_as_a_draft_and_is_accrued_once(client, db, salon):
    employee = _employee(client, salon, '1')
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    assert salary['status'] == 'draft' and salary['accrued_at'] is None
    accrued = _ok(_accrue(client, salon, employee, salary), 'accrue')
    assert accrued['status'] == 'accrued' and accrued['accrued_at'] and accrued['accrued_total'] == pytest.approx(50)
    again = _accrue(client, salon, employee, salary)
    assert again.status_code == 400 and again.json()['error']['detail']['reason'] == 'payroll_already_accrued'


def test_an_accrued_calculation_is_recounted_only_on_purpose(client, db, salon):
    employee = _employee(client, salon, '2')
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    _ok(_accrue(client, salon, employee, salary), 'accrue')
    refused = client.post(f"/employees/{employee['id']}/salary/calculate", headers=salon['headers'], json=_period(salon))
    assert refused.status_code == 400 and refused.json()['error']['detail']['reason'] == 'payroll_accrued'
    recounted = _ok(client.post(f"/employees/{employee['id']}/salary/calculate", headers=salon['headers'],
                                json={**_period(salon), 'recount_accrued': True}), 'recount')
    assert recounted['id'] == salary['id'] and recounted['status'] == 'draft' and recounted['accrued_at'] is None


def test_no_discrepancy_while_nothing_changed_and_the_dry_run_saves_nothing(client, db, salon):
    employee = _employee(client, salon, '3')
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    _ok(_accrue(client, salon, employee, salary), 'accrue')
    found = _discrepancies(client, salon, employee, salary)
    assert found == {'changed': False, 'accrued_total': pytest.approx(50), 'total_now': pytest.approx(50), 'visits': []}
    db.expire_all()
    assert db.get(SalaryCalculation, salary['id']).status == 'accrued'


def test_a_visit_added_after_the_accrual_shows(client, db, salon):
    employee = _employee(client, salon, '4')
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    _ok(_accrue(client, salon, employee, salary), 'accrue')
    late = _paid_visit(client, db, salon, employee, price=40, hours=2)
    found = _discrepancies(client, salon, employee, salary)
    assert found['changed'] is True
    assert found['total_now'] == pytest.approx(70)
    assert found['visits'] == [{'visit_id': late['id'], 'change': 'added', 'accrued': 0.0, 'now': pytest.approx(20)}]
    db.expire_all()
    lines = db.query(SalaryCalculationLine).filter(SalaryCalculationLine.salary_calculation_id == salary['id']).count()
    assert lines == 1  # the dry run did not touch the saved lines


def test_a_draft_has_no_discrepancies(client, db, salon):
    employee = _employee(client, salon, '5')
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    response = client.get(f"/employees/{employee['id']}/salary/{salary['id']}/discrepancies", headers=salon['headers'])
    assert response.status_code == 400 and response.json()['error']['detail']['reason'] == 'payroll_not_accrued'


def test_staff_cannot_accrue(client, db, salon, headers_for):
    from app.db.models.user import User
    employee = _employee(client, salon, '6')
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    staff = headers_for(db.get(User, employee['employee_user_id']))
    assert client.post(f"/employees/{employee['id']}/salary/{salary['id']}/accrue", headers=staff).status_code == 403
