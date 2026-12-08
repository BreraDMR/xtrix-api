"""A visit paid by bank transfer is a transfer, not "other" - same choice as expenses, sales and accounts."""
from datetime import timedelta

import pytest

from app.api.core import import_service
from app.api.core.clock import utcnow


def ok(response):
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture
def salon(client, make_user, headers_for):
    owner = make_user('business_owner')
    oh = headers_for(owner)
    ok(client.post('/businesses/', json={'name': 'Transfer Salon', 'business_type': 'salon'}, headers=oh))
    customer = ok(client.post('/clients/', json={'full_name': 'Transfer Client'}, headers=oh))
    service = ok(client.post('/services/', json={'name': 'Transfer Cut', 'price': 700, 'duration_minutes': 30,
                                                 'specialist_id': owner.id}, headers=oh))
    start = (utcnow() - timedelta(days=1)).replace(second=0, microsecond=0)
    body = {'client_id': customer['id'], 'specialist_id': owner.id, 'service_id': service['id'],
            'date_start': start.isoformat()}
    return dict(owner=owner, oh=oh, body=body)


def test_a_completed_visit_can_be_paid_by_transfer(client, salon):
    created = ok(client.post('/visits/', json={**salon['body'], 'status': 'completed', 'price': 700,
                                                'payment_method': 'transfer'}, headers=salon['oh']))
    assert created['payment_method'] == 'transfer'
    stats = ok(client.get('/analytics/payments/statistics', headers=salon['oh']))
    assert stats['payments_by_method']['transfer']['count'] == 1
    assert stats['transfer_payments']['total'] == 700.0


def test_an_existing_visit_can_be_switched_to_transfer(client, salon):
    visit = ok(client.post('/visits/', json={**salon['body'], 'status': 'planned'}, headers=salon['oh']))
    done = ok(client.put(f"/visits/{visit['id']}", json={'status': 'completed', 'price': 700,
                                                         'payment_method': 'transfer'}, headers=salon['oh']))
    assert done['status'] == 'completed' and done['payment_method'] == 'transfer'
    # a made-up method is still refused
    bad = client.put(f"/visits/{visit['id']}", json={'payment_method': 'barter'}, headers=salon['oh'])
    assert bad.status_code == 422


def test_import_reads_transfer_as_a_payment_method():
    assert import_service._parse_choice('Transfer', import_service.PAYMENT_METHODS,
                                        'visit_payment_method') == 'transfer'
