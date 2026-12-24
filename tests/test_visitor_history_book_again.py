"""W89: the visitor can book the same services again from history.

The history names the salon's online booking address only while booking is on, and
the services to book again - in visit order, only those the salon still offers (active,
not deleted or archived, with a duration). Raw catalog ids of a line stay internal.
"""
from datetime import timedelta
from decimal import Decimal
import importlib

import pytest
from sqlalchemy import delete

from app.db.models.public_booking import PublicBookingSettings
from app.db.models.service import Service
from app.db.models.visit import Visit
from app.db.models.visit_item import VisitItem
from tests import test_visitor_history as base


@pytest.fixture
def world(db):
    return base.world.__wrapped__(db)


def views():
    return importlib.import_module('app.api.core.visitor_history_views')


def _service(db, world, name):
    service = Service(name=name, business_id=world['a'], specialist_id=world['staff_a'], duration_minutes=45,
                      price=Decimal('500'))
    db.add(service)
    db.flush()
    return service.id


def test_history_names_booking_address_only_while_online_booking_is_on(db, world):
    base.grant(db, world)
    settings = PublicBookingSettings(business_id=world['a'], slug='salon-a', is_enabled=True)
    db.add(settings)
    db.commit()
    entries = views().list_visits(db, world['one']).entries
    assert {entry.business.booking_slug for entry in entries} == {'salon-a'}
    assert views().get_visit(db, world['one'], world['a2']).business.booking_slug == 'salon-a'

    settings.is_enabled = False
    db.commit()
    assert views().get_visit(db, world['one'], world['a2']).business.booking_slug is None


def test_history_without_booking_settings_has_no_booking_address(db, world):
    base.grant(db, world, actor='two', business='b')
    db.commit()
    entries = views().list_visits(db, world['two']).entries
    assert entries and all(entry.business.booking_slug is None for entry in entries)


def test_other_salon_booking_address_does_not_leak_into_history(db, world):
    base.grant(db, world)
    db.add(PublicBookingSettings(business_id=world['b'], slug='salon-b', is_enabled=True))
    db.commit()
    entries = views().list_visits(db, world['one']).entries
    assert entries and all(entry.business.booking_slug is None for entry in entries)


def _lines(db, world, visit_id, services):
    visit = db.get(Visit, visit_id)
    db.execute(delete(VisitItem).where(VisitItem.visit_id == visit_id))
    start = visit.date_start
    for position, service_id in enumerate(services):
        db.add(VisitItem(visit_id=visit_id, position=position, service_id=service_id,
                         service_name=f'Line {position}', duration_minutes=15, specialist_id=world['staff_a'],
                         date_start=start + timedelta(minutes=15 * position),
                         date_end=start + timedelta(minutes=15 * (position + 1))))
    db.flush()


def _with_booking(db, world):
    db.add(PublicBookingSettings(business_id=world['a'], slug='salon-a', is_enabled=True))


def test_rebook_services_follow_visit_order_without_repeats_or_unknown_lines(db, world):
    first, second = _service(db, world, 'Cut'), _service(db, world, 'Colour')
    _lines(db, world, world['a2'], [second, None, first, second])
    _with_booking(db, world)
    base.grant(db, world, visit=world['a2'])
    db.commit()
    assert views().get_visit(db, world['one'], world['a2']).rebook_service_ids == (second, first)


@pytest.mark.parametrize('change', [
    {'deleted_at': base.NOW}, {'archived_at': base.NOW}, {'is_active': False}, {'duration_minutes': None}])
def test_services_no_longer_offered_are_not_proposed(db, world, change):
    first, second = _service(db, world, 'Cut'), _service(db, world, 'Colour')
    _lines(db, world, world['a2'], [first, second])
    for key, value in change.items():
        setattr(db.get(Service, second), key, value)
    _with_booking(db, world)
    base.grant(db, world, visit=world['a2'])
    db.commit()
    assert views().get_visit(db, world['one'], world['a2']).rebook_service_ids == (first,)


def test_another_salons_service_is_not_proposed(db, world):
    foreign = Service(name='Foreign', business_id=world['b'], specialist_id=world['staff_b'], duration_minutes=30)
    db.add(foreign)
    db.flush()
    _lines(db, world, world['a2'], [foreign.id])
    _with_booking(db, world)
    base.grant(db, world, visit=world['a2'])
    db.commit()
    assert views().get_visit(db, world['one'], world['a2']).rebook_service_ids == ()


def test_visit_without_lines_proposes_its_own_service(db, world):
    first = _service(db, world, 'Cut')
    db.execute(delete(VisitItem).where(VisitItem.visit_id == world['a2']))
    db.get(Visit, world['a2']).service_id = first
    _with_booking(db, world)
    base.grant(db, world, visit=world['a2'])
    db.commit()
    assert views().get_visit(db, world['one'], world['a2']).rebook_service_ids == (first,)


def test_nothing_is_proposed_while_online_booking_is_off(db, world):
    first = _service(db, world, 'Cut')
    _lines(db, world, world['a2'], [first])
    base.grant(db, world, visit=world['a2'])
    db.commit()
    assert views().get_visit(db, world['one'], world['a2']).rebook_service_ids is None


def test_api_returns_booking_address_and_rebook_services(client, db, world):
    from tests.test_visitor_history_api import access
    headers, _, _ = access(db, world)
    first = _service(db, world, 'Cut')
    _lines(db, world, world['a2'], [first])
    base.grant(db, world, visit=world['a2'])
    _with_booking(db, world)
    db.commit()
    response = client.get(f"/visitor/visits/{world['a2']}", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['business']['booking_slug'] == 'salon-a'
    assert data['rebook_service_ids'] == [first]
    assert 'service_id' not in data and all('service_id' not in item for item in data['items'])
