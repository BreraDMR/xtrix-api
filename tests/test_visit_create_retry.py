"""XT-1169: a CRM visit sent again with the same client_request_id (the answer got lost) is the same visit."""
from datetime import timedelta

from app.db.models.visit import Visit
from tests.test_multi_service import _ok

pytest_plugins = ["tests.test_multi_service"]


def _body(salon, key, hours=0):
    return {'client_id': salon['client']['id'], 'specialist_id': 0, 'service_id': salon['first']['id'], 'status': 'planned',
            'date_start': (salon['start'] + timedelta(hours=hours)).isoformat(), 'client_request_id': key}


def test_a_repeated_create_returns_the_visit_already_made(client, db, salon):
    first = _ok(client.post('/visits/', headers=salon['headers'], json=_body(salon, 'crm-retry-0001')), 'visit')
    again = client.post('/visits/', headers=salon['headers'], json=_body(salon, 'crm-retry-0001'))
    assert again.status_code == 200, again.text
    assert again.json()['id'] == first['id']
    assert db.query(Visit).filter(Visit.client_request_id == 'crm-retry-0001').count() == 1


def test_another_key_is_another_visit(client, db, salon):
    _ok(client.post('/visits/', headers=salon['headers'], json=_body(salon, 'crm-retry-0002')), 'visit')
    other = client.post('/visits/', headers=salon['headers'], json=_body(salon, 'crm-retry-0003', hours=2))
    assert other.status_code == 200, other.text
    # the same time without a key is still refused as taken
    taken = client.post('/visits/', headers=salon['headers'], json={**_body(salon, 'x'), 'client_request_id': None})
    assert taken.status_code == 409, taken.text


def test_the_key_of_another_salon_is_not_shared(client, db, salon, make_user, headers_for):
    _ok(client.post('/visits/', headers=salon['headers'], json=_body(salon, 'crm-retry-0004')), 'visit')
    owner = make_user('business_owner', full_name='Other Owner', email='other.retry@example.com')
    headers = headers_for(owner)
    _ok(client.post('/businesses/', json={'name': 'Other', 'business_type': 'salon', 'timezone': 'Europe/Prague'},
                    headers=headers), 'business')
    guest = _ok(client.post('/clients/', json={'full_name': 'Other Client', 'contact_phone': '+420700555999'},
                            headers=headers), 'client')
    mine = client.post('/visits/', headers=headers, json={
        'client_id': guest['id'], 'specialist_id': 0, 'service_name': 'Cut', 'price': 10, 'status': 'planned',
        'date_start': (salon['start'] + timedelta(days=1)).isoformat(),
        'date_end': (salon['start'] + timedelta(days=1, hours=1)).isoformat(), 'client_request_id': 'crm-retry-0004'})
    assert mine.status_code == 200, mine.text
    assert db.query(Visit).filter(Visit.client_request_id == 'crm-retry-0004').count() == 2


def test_a_series_with_a_key_still_books_every_visit(client, db, make_user, headers_for):
    from datetime import datetime
    from tests.test_recurring_visits import _body as series_body, _salon as series_salon
    t = series_salon(client, make_user, headers_for, "Alpha", "+42070079")
    body = series_body(t, datetime(2030, 10, 15, 10, 0))
    body["visit"]["client_request_id"] = "crm-series-0001"
    response = client.post("/visits/series", json=body, headers=t["headers"])
    assert response.status_code == 200, response.text
    assert len(set(response.json()["created"])) == 4
