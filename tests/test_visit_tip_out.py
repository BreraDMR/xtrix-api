"""XT-1173: the visit answer carries its tip, hidden like the price from those who don't see money."""
from datetime import timedelta
from decimal import Decimal

from app.api.v1.endpoints.visits import _visit_response
from app.db.models.visit import Visit
from tests.test_multi_service import _ok

pytest_plugins = ["tests.test_multi_service"]


def test_the_visit_shows_its_tip_to_who_sees_money(client, db, salon):
    visit = _ok(client.post('/visits/', headers=salon['headers'], json={
        'client_id': salon['client']['id'], 'specialist_id': 0, 'service_id': salon['first']['id'],
        'status': 'planned', 'date_start': (salon['start'] + timedelta(hours=3)).isoformat()}), 'visit')
    row = db.get(Visit, visit['id'])
    row.tip_amount = Decimal('50.00')
    db.commit()
    shown = _ok(client.get(f"/visits/{visit['id']}", headers=salon['headers']), 'visit')
    assert float(shown['tip_amount']) == 50
    listed = _ok(client.get('/visits/', headers=salon['headers']), 'visits')['items']
    assert float(next(v for v in listed if v['id'] == visit['id'])['tip_amount']) == 50
    hidden = _visit_response(row, include_financials=False)
    assert hidden.tip_amount is None and hidden.price is None
