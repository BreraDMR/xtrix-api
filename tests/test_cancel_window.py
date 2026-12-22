"""R5: how long before a visit a guest may still cancel or move it online is a salon setting (24 h by default).

The public booking page, the visitor's cabinet and the AI administrator all go by the same number. A late cancel
(`late_cancel_window_hours`) is another thing: it marks a cancel inside the salon's own window, it does not refuse it.
"""
from datetime import datetime, timedelta
from types import SimpleNamespace

from app.api.core import booking_manage_policy as policy
from app.api.core.visitor_booking_policy import BookingManageFacts, booking_manage_eligibility
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok, _salon

NOW = datetime(2026, 10, 24, 12)


def test_the_window_decides_cancel_and_reschedule():
    visit = SimpleNamespace(status="planned", date_start=NOW + timedelta(hours=30))
    assert policy.cancellation_block_reason(visit, NOW) is None
    assert policy.cancellation_block_reason(visit, NOW, window_hours=48) == "booking_cancel_too_late"
    assert policy.reschedule_block_reason(visit, NOW, window_hours=48) == "booking_reschedule_too_late"
    soon = SimpleNamespace(status="planned", date_start=NOW + timedelta(hours=1))
    assert policy.cancellation_block_reason(soon, NOW, window_hours=0) is None
    assert policy.reschedule_block_reason(soon, NOW, window_hours=0) is None


def test_the_cabinet_eligibility_uses_the_salon_window():
    facts = BookingManageFacts(status="planned", start=NOW + timedelta(hours=30), business_write_available=True,
                               reschedule_catalog_available=True, cancel_window_hours=48)
    result = booking_manage_eligibility(facts, now=NOW)
    assert result.cancel.reason == "booking_cancel_too_late"
    assert result.reschedule.reason == "booking_reschedule_too_late"


def test_the_salon_sets_the_window_and_the_booking_page_follows_it(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Windowside")
    assert salon["business"]["cancel_window_hours"] == 24
    start, _day = _local_utc(days_ahead=2)
    booked = _ok(_book(client, salon, _body(salon, start, "window-guest")), "booking")
    token = {"X-Booking-Token": booked["manage_token"]}
    assert _ok(client.get("/public/booking-management", headers=token), "summary")["cancel_window_hours"] == 24
    _ok(client.put(f"/businesses/{salon['business']['id']}", json={"cancel_window_hours": 96},
                   headers=salon["headers"]), "window")
    assert _ok(client.get("/public/booking-management", headers=token), "summary")["cancel_window_hours"] == 96
    refused = client.post("/public/booking-management/cancel", headers=token)
    assert refused.status_code == 409, refused.text
    assert client.put(f"/businesses/{salon['business']['id']}", json={"cancel_window_hours": 1000},
                      headers=salon["headers"]).status_code == 422


def test_the_ai_administrator_names_the_window():
    from app.ai import chat_admin
    from app.db.models.business import Business
    business = Business(name="Window Salon", timezone="Europe/Prague", cancel_window_hours=48)
    assert "until 48 hours before the visit" in chat_admin._system(business)
    business.cancel_window_hours = 0
    assert "until the visit starts" in chat_admin._system(business)


def test_the_visitor_cabinet_gets_the_window():
    from app.schemas.visitor_history import VisitorHistoryBusiness
    assert VisitorHistoryBusiness(name="S", address=None, phone=None, email=None, timezone=None).cancel_window_hours == 24
