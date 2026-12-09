"""F3b: bonus and deduction templates, as Altegio's: a name, a type and a default sum the salon picks when adding
an adjustment to a calculation. Owner-level, per salon; archived, not deleted."""
from tests.test_multi_service import _ok
from tests.test_payroll_materials import _employee

pytest_plugins = ["tests.test_multi_service"]


def _template(client, headers, **body):
    return client.post('/payroll/adjustment-templates', headers=headers,
                       json={'name': 'Late', 'type': 'penalty', 'amount': 10, **body})


def test_templates_are_made_listed_changed_and_archived(client, db, salon):
    late = _ok(_template(client, salon['headers']), 'template')
    assert late == {**late, 'name': 'Late', 'type': 'penalty', 'amount': 10.0, 'currency': None}
    bonus = _ok(_template(client, salon['headers'], name='Plan met', type='bonus', amount=500, currency='CZK'), 'bonus')
    listed = _ok(client.get('/payroll/adjustment-templates', headers=salon['headers']), 'list')
    assert [t['name'] for t in listed] == ['Late', 'Plan met']
    changed = _ok(client.put(f"/payroll/adjustment-templates/{late['id']}", headers=salon['headers'],
                             json={'name': 'Late arrival', 'type': 'penalty', 'amount': 15}), 'change')
    assert changed['name'] == 'Late arrival' and changed['amount'] == 15.0
    assert client.delete(f"/payroll/adjustment-templates/{bonus['id']}", headers=salon['headers']).status_code == 204
    assert [t['id'] for t in _ok(client.get('/payroll/adjustment-templates', headers=salon['headers']), 'list')] == [late['id']]


def test_a_template_is_validated(client, db, salon):
    assert _template(client, salon['headers'], type='materials').status_code == 422  # automatic lines are not templates
    assert _template(client, salon['headers'], amount=-5).status_code == 422  # the type gives the sign
    assert _template(client, salon['headers'], name='').status_code == 422
    assert _template(client, salon['headers'], currency='EURO').status_code == 422


def test_staff_and_other_salons_cannot_touch_templates(client, db, salon, make_user, headers_for):
    from app.db.models.user import User
    employee = _employee(client, salon, '1')
    staff = headers_for(db.get(User, employee['employee_user_id']))
    assert client.get('/payroll/adjustment-templates', headers=staff).status_code == 403
    assert _template(client, staff).status_code == 403
    late = _ok(_template(client, salon['headers']), 'template')
    other = make_user('business_owner', full_name='Other Owner', email='other.templates@example.com')
    other_headers = headers_for(other)
    _ok(client.post('/businesses/', json={'name': 'Other', 'business_type': 'salon', 'timezone': 'Europe/Prague'},
                    headers=other_headers), 'other salon')
    assert client.put(f"/payroll/adjustment-templates/{late['id']}", headers=other_headers,
                      json={'name': 'Mine', 'type': 'bonus', 'amount': 1}).status_code == 404
    assert client.delete(f"/payroll/adjustment-templates/{late['id']}", headers=other_headers).status_code == 404
    assert client.get('/payroll/adjustment-templates', headers=other_headers).json() == []
