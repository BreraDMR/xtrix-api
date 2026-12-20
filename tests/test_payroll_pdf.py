"""F4: a payroll calculation as a PDF - the period, the master, the lines, the adjustments, payments and what is
left to pay; for whoever may read the calculation, the master included. Cyrillic and Czech names render."""
from tests.test_multi_service import _ok
from tests.test_payroll_lines import _lines
from tests.test_payroll_materials import _calculate, _employee, _paid_visit

pytest_plugins = ["tests.test_multi_service"]


def _pdf(client, headers, employee_id, salary_id):
    return client.get(f"/employees/{employee_id}/salary/{salary_id}/pdf", headers=headers)


def test_the_owner_downloads_the_calculation_as_a_pdf(client, db, salon):
    _ok(client.put(f"/services/{salon['first']['id']}", headers=salon['headers'], json={'name': 'Стрижка — Střih'}), 'name')
    employee = _employee(client, salon, '1')
    _paid_visit(client, db, salon, employee)
    salary = _calculate(client, salon, employee['id'])
    assert len(_lines(client, salon['headers'], employee['id'], salary)) == 1
    response = _pdf(client, salon['headers'], employee['id'], salary['id'])
    assert response.status_code == 200, response.text
    assert response.headers['content-type'] == 'application/pdf'
    assert response.content.startswith(b'%PDF')
    assert 'attachment' in response.headers['content-disposition'] and '.pdf' in response.headers['content-disposition']
    assert 'no-store' in response.headers.get('cache-control', '')


def test_the_pdf_renders_the_text_it_is_given():
    from datetime import datetime
    from decimal import Decimal
    from types import SimpleNamespace
    from app.api.core.payroll_pdf import render_salary_pdf
    calc = SimpleNamespace(period_start=datetime(2026, 12, 1), period_end=datetime(2027, 1, 1), currency='CZK',
                           status='draft', total_revenue_exact=Decimal('100'), commission_amount_exact=Decimal('50'),
                           base_salary_exact=Decimal('0'), total_with_adjustments_exact=Decimal('60'),
                           paid_amount_exact=Decimal('0'), rule_applied=None, warnings={})
    line = SimpleNamespace(visit_date=datetime(2026, 12, 2, 10), service_name='Стрижка — Střih', price=Decimal('100'),
                           base=Decimal('100'), kind='percent', value=Decimal('50'), amount=Decimal('50'),
                           marks=['payment_missing'])
    adjustment = SimpleNamespace(type='bonus', amount_exact=Decimal('10'), description='Plán splněn')
    pdf = render_salary_pdf(calc, master='Анна Nováková', salon='Salon Růže', lines=[line], adjustments=[adjustment],
                            payments=[], locale='ru', compress=False)
    assert pdf.startswith(b'%PDF') and len(pdf) > 2000


def test_the_master_downloads_own_and_not_a_colleagues(client, db, salon, headers_for):
    from app.db.models.user import User
    employee = _employee(client, salon, '2')
    colleague = _employee(client, salon, '3')
    _paid_visit(client, db, salon, employee)
    _paid_visit(client, db, salon, colleague, hours=2)
    own = _calculate(client, salon, employee['id'])
    theirs = _calculate(client, salon, colleague['id'])
    staff = headers_for(db.get(User, employee['employee_user_id']))
    assert _pdf(client, staff, employee['id'], own['id']).status_code == 200
    assert _pdf(client, staff, colleague['id'], theirs['id']).status_code in (403, 404)
    assert _pdf(client, staff, employee['id'], theirs['id']).status_code == 404


def test_the_statement_has_labels_in_every_language():
    # Czech comes as "cs" since J1; a missing language would quietly print the English sheet
    from app.api.core.i18n import SUPPORTED_LOCALES
    from app.api.core.payroll_pdf import LABELS
    assert set(LABELS) == set(SUPPORTED_LOCALES)
    assert all(set(texts) == set(LABELS['en']) for texts in LABELS.values())
