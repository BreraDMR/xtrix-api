"""XT-1164: a refused move says why - too soon, too far ahead, outside the working hours or already booked."""
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.api.core.booking_manage_policy import BookingActionNotAllowed
from app.api.core.visitor_reschedule import reschedule_visit
from app.db.models.business import Business
from app.db.models.work_schedule import WorkSchedule
from app.db.models.visit import Visit
from tests import test_visitor_reschedule_core as core
from tests import test_visitor_cancel_core as base
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok, _salon

world = core.world
author = core.author


def refusal(db, w, start):
    with pytest.raises(BookingActionNotAllowed) as exc:
        reschedule_visit(db, w['raw'], w['visit'], start)
    db.rollback()
    return exc.value.reason


def test_a_booked_time_is_called_booked(db, world):
    w = world
    db.add(Visit(business_id=w['business'], client_id=w['other_client'], specialist_id=w['staff'],
                 date_start=w['new_start'] + timedelta(minutes=50), date_end=w['new_start'] + timedelta(minutes=80),
                 status='planned'))
    db.commit()
    assert refusal(db, w, w['new_start']) == 'booking_reschedule_slot_busy'


def test_a_closed_day_is_called_outside_the_working_hours(db, world):
    w = world
    db.query(WorkSchedule).delete(); db.commit()
    assert refusal(db, w, w['new_start']) == 'booking_reschedule_outside_hours'


def test_too_soon_and_too_far_ahead(db, world):
    w = world
    assert refusal(db, w, author.NOW - timedelta(minutes=1)) == 'booking_reschedule_too_soon'
    horizon = db.get(Business, w['business']).booking_horizon_days
    assert refusal(db, w, author.NOW + timedelta(days=horizon + 5)) == 'booking_reschedule_too_far'


def test_the_visitor_api_answers_with_the_reason_in_the_guests_language(client, db, world):
    w = world
    db.query(WorkSchedule).delete(); db.commit()
    before = base.state(db, w); db.rollback()
    response = client.post(f"/visitor/visits/{w['visit']}/reschedule",
                           headers={'X-Visitor-Token': w['raw'], 'Accept-Language': 'ru'},
                           json={'start': w['new_start'].isoformat() + 'Z'})
    assert response.status_code == 409, response.text
    detail = response.json()['error']['detail']
    assert detail['code'] == 'booking_reschedule_outside_hours'
    assert 'не работает' in response.json()['error']['message']
    with Session(db.get_bind()) as observer:
        assert base.state(observer, w) == before


def test_the_manage_link_says_outside_the_working_hours(client, make_user, headers_for, db):
    from app.api.core.booking_manage_access import issue_token
    salon = _salon(client, make_user, headers_for, 'Reasons')
    start, _day = _local_utc(days_ahead=5, hour=10)
    booked = _ok(_book(client, salon, _body(salon, start, 'reasons-1')), 'book')
    raw, _ = issue_token(db, db.get(Visit, booked['id']))
    night, _ = _local_utc(days_ahead=6, hour=3)
    response = client.post('/public/booking-management/reschedule', headers={'X-Booking-Token': raw},
                           json={'start': night})
    assert response.status_code == 409, response.text
    assert response.json()['error']['detail']['code'] == 'booking_reschedule_outside_hours'
