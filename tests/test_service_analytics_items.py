"""XT-1163: per-service analytics split a visit of several services across its services."""
from datetime import datetime, timedelta
from decimal import Decimal

from app.api.core.advanced_analytics import get_service_and_specialist_analytics
from app.db.models.visit import Visit
from app.db.models.visit_item import VisitItem
from tests import test_financial_currency_report as currency_report

salon = currency_report.salon
world = currency_report.world


def visit(db, w, price, items, start):
    """items: [(service index, own price)]; the visit price is what the client paid in total."""
    row = Visit(client_id=w['customer']['id'], specialist_id=w['staff'].id, business_id=w['business']['id'],
                service_id=w['services'][items[0][0]]['id'], price=price, currency_snapshot='CZK',
                status='completed', payment_method='cash', date_start=start, date_end=start + timedelta(hours=1))
    db.add(row); db.flush()
    for position, (index, own) in enumerate(items):
        db.add(VisitItem(visit_id=row.id, position=position, service_id=w['services'][index]['id'],
                         specialist_id=w['staff'].id, service_name=w['services'][index]['name'], price=own,
                         duration_minutes=30, date_start=start, date_end=start + timedelta(minutes=30)))
    db.commit()
    return row


def by_service(value):
    return {row['service_id']: row for row in value['services']}


def test_a_visit_of_two_services_counts_for_both_split_by_their_prices(db, world):
    w = world
    first, second = w['services'][0]['id'], w['services'][1]['id']
    # 900 paid for 600 + 300 (a 10 % discount on 1000 would be 900 for 666.67 + 333.33 - here prices add up)
    visit(db, w, 900, [(0, Decimal('600')), (1, Decimal('300'))], datetime(2026, 10, 2, 9))
    # a discount: 800 paid for 600 + 400 - each service gets its part of what was paid
    visit(db, w, 800, [(0, Decimal('600')), (1, Decimal('400'))], datetime(2026, 10, 3, 9))
    rows = by_service(get_service_and_specialist_analytics(db, business_id=w['business']['id']))
    assert rows[first]['visit_count'] == 2 and rows[second]['visit_count'] == 2
    assert Decimal(str(rows[first]['total_revenue'])) == Decimal('1080.00')   # 600 + 480
    assert Decimal(str(rows[second]['total_revenue'])) == Decimal('620.00')   # 300 + 320
    # the specialists' side still counts the visit once, with its whole price
    staff = {row['specialist_id']: row for row in get_service_and_specialist_analytics(
        db, business_id=w['business']['id'])['specialists']}[w['staff'].id]
    assert staff['visit_count'] == 2 and Decimal(str(staff['total_revenue'])) == Decimal('1700.00')


def test_the_split_keeps_every_cent(db, world):
    w = world
    first, second = w['services'][0]['id'], w['services'][1]['id']
    visit(db, w, 100, [(0, Decimal('1')), (1, Decimal('2'))], datetime(2026, 10, 4, 9))
    rows = by_service(get_service_and_specialist_analytics(db, business_id=w['business']['id']))
    total = Decimal(str(rows[first]['total_revenue'])) + Decimal(str(rows[second]['total_revenue']))
    assert total == Decimal('100.00')


def test_a_one_service_visit_without_items_still_counts(db, world):
    w = world
    start = datetime(2026, 10, 5, 9)
    db.add(Visit(client_id=w['customer']['id'], specialist_id=w['staff'].id, business_id=w['business']['id'],
                 service_id=w['services'][1]['id'], price=250, currency_snapshot='CZK', status='completed',
                 payment_method='cash', date_start=start, date_end=start + timedelta(minutes=30)))
    db.commit()
    rows = by_service(get_service_and_specialist_analytics(db, business_id=w['business']['id']))
    assert rows[w['services'][1]['id']]['visit_count'] == 1
    assert Decimal(str(rows[w['services'][1]['id']]['total_revenue'])) == Decimal('250.00')


def test_popular_services_count_every_service_of_a_visit(db, world):
    from app.api.core.analytics import get_popular_services
    w = world
    visit(db, w, 900, [(0, Decimal('600')), (1, Decimal('300'))], datetime(2026, 10, 6, 9))
    rows = {row['service_id']: row for row in get_popular_services(db, business_id=w['business']['id'])}
    assert rows[w['services'][1]['id']]['visit_count'] == 1
    assert Decimal(str(rows[w['services'][1]['id']]['total_revenue'])) == Decimal('300.00')
    assert len(get_popular_services(db, business_id=w['business']['id'], limit=1)) == 1
