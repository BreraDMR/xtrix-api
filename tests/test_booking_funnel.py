"""R20: how far guests get on the online booking page - opened, picked a service, a time, booked.

Only counters per salon, salon-local day, step and link source: no visitor id, no cookie, no IP.
"""
from datetime import datetime, timedelta

from app.db.models.booking_funnel import BookingFunnelDay
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok, _salon


def _step(client, salon, step, source=None):
    body = {"step": step} if source is None else {"step": step, "source": source}
    return client.post(f"/public/booking/{salon['slug']}/funnel", json=body)


def _report(client, salon, headers=None):
    day = datetime.utcnow().date()
    return client.get("/analytics/booking-funnel", headers=headers or salon["headers"], params={
        "date_from": (day - timedelta(days=2)).isoformat(), "date_to": (day + timedelta(days=2)).isoformat()})


def test_steps_and_bookings_are_counted_by_source(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, "Funnel")
    for _ in range(3):
        assert _step(client, salon, "opened", "instagram").status_code == 204
    assert _step(client, salon, "opened").status_code == 204
    assert _step(client, salon, "service", "instagram").status_code == 204
    assert _step(client, salon, "time", "instagram").status_code == 204
    noon, _ = _local_utc(hour=12)
    _ok(_book(client, salon, _body(salon, noon, "funnel-one-1", utm_source="instagram")), "booking")
    # a retry of the same booking is not a second booking
    _ok(_book(client, salon, _body(salon, noon, "funnel-one-1", utm_source="instagram")), "retry")

    body = _ok(_report(client, salon), "report")
    sources = {row["source"]: row for row in body["sources"]}
    assert sources["instagram"] == {"source": "instagram", "opened": 3, "service": 1, "time": 1, "booked": 1}
    assert sources[""]["opened"] == 1
    assert body["totals"] == {"opened": 4, "service": 1, "time": 1, "booked": 1}
    assert len(body["days"]) == 1 and body["days"][0]["opened"] == 4

    # nothing about the visitor is kept, only the counters
    columns = set(BookingFunnelDay.__table__.columns.keys())
    assert columns == {"id", "business_id", "day", "step", "source", "count"}


def test_bad_steps_and_closed_links(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Strict")
    assert _step(client, salon, "booked").status_code == 422  # only the server counts bookings
    assert _step(client, salon, "opened", "x" * 101).status_code == 422
    closed = _salon(client, make_user, headers_for, "Hidden", enable=False)
    assert _step(client, closed, "opened").status_code == 404


def test_report_is_the_salons_own(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, "Mine")
    assert _step(client, salon, "opened").status_code == 204
    from app.db.models.user import User
    staff = db.query(User).filter(User.id == salon["employee_id"]).one()
    assert _report(client, salon, headers_for(staff)).status_code == 403
    other = make_user("business_owner")
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon"}, headers=headers_for(other)), "o")
    assert _ok(_report(client, salon, headers_for(other)), "other")["totals"]["opened"] == 0
