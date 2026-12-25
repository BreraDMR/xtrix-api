"""XT-1199: the free starts a guest can move their own visit to - the whole chain, their own visit not in the way."""
from datetime import datetime, timedelta

from app.db.models.visit import Visit
from tests import test_visitor_reschedule_core as core
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok, _salon

world = core.world


def starts(body):
    return [datetime.fromisoformat(slot['start'].replace('Z', '+00:00')).replace(tzinfo=None)
            for day in body['days'] for slot in day['slots']]


def test_the_visitor_sees_free_starts_without_the_booked_ones(client, db, world, monkeypatch):
    from app.api.v1.endpoints import visitor_history
    w = world
    monkeypatch.setattr(visitor_history, 'utcnow', lambda: w['clock'][0])
    day = w['new_start'].date()
    taken = datetime.combine(day, datetime.min.time()) + timedelta(hours=15)
    db.add(Visit(business_id=w['business'], client_id=w['other_client'], specialist_id=w['staff'],
                 date_start=taken, date_end=taken + timedelta(minutes=30), status='planned'))
    db.commit()
    response = client.get(f"/visitor/visits/{w['visit']}/reschedule-slots",
                          params={'date_from': day.isoformat()}, headers={'X-Visitor-Token': w['raw']})
    assert response.status_code == 200, response.text
    free = starts(response.json())
    assert free and all(start.date() == day for start in free)
    # the sold chain runs 60 min with 5 before and 10 after: nothing may touch 15:00-15:30
    assert not [s for s in free if s - timedelta(minutes=5) < taken + timedelta(minutes=30)
                and s + timedelta(minutes=70) > taken]
    assert taken - timedelta(minutes=75) in free


def test_another_visitor_gets_nothing(client, db, world):
    w = world
    response = client.get(f"/visitor/visits/{w['visit']}/reschedule-slots",
                          params={'date_from': w['new_start'].date().isoformat()}, headers={'X-Visitor-Token': w['other_raw']})
    assert response.status_code in (401, 404), response.text


def test_the_booking_link_sees_its_own_time_as_free_and_the_working_hours_only(client, make_user, headers_for, db):
    from app.api.core.booking_manage_access import issue_token
    salon = _salon(client, make_user, headers_for, 'Slots')
    start, day = _local_utc(days_ahead=5, hour=10)
    booked = _ok(_book(client, salon, _body(salon, start, 'slots-0001')), 'book')
    other, _ = _local_utc(days_ahead=5, hour=13)
    _ok(_book(client, salon, _body(salon, other, 'slots-0002', email='other@example.com', full_name='Other Guest')), 'other')
    raw, _ = issue_token(db, db.get(Visit, booked['id']))
    response = client.get('/public/booking-management/reschedule-slots', params={'date_from': day.isoformat()},
                          headers={'X-Booking-Token': raw})
    assert response.status_code == 200, response.text
    free = starts(response.json())
    at = lambda iso: datetime.fromisoformat(iso.replace('Z', '+00:00')).replace(tzinfo=None)
    assert at(start) in free          # its own time is not in its way
    assert at(other) not in free      # the other guest's is
    assert len(free) == len(set(free)) and all(9 <= (s + timedelta(hours=1)).hour < 17 for s in free)


def test_the_range_is_two_weeks_at_most(client, db, world):
    w = world
    day = w['new_start'].date()
    response = client.get(f"/visitor/visits/{w['visit']}/reschedule-slots",
                          params={'date_from': day.isoformat(), 'date_to': (day + timedelta(days=20)).isoformat()},
                          headers={'X-Visitor-Token': w['raw']})
    assert response.status_code == 422, response.text
