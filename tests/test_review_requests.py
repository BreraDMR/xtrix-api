"""D9: after a completed visit the client is asked for a review.

Everyone who answers gets the salon's Google link, whatever the rating (decision 22.11: no gating).
A low rating (3 or less) is what the salon owner sees and hears about. The request is a service
message about a visit that happened, not marketing: it needs the salon's switch, not a consent.
"""
from datetime import timedelta
from urllib.parse import unquote

import pytest

from app.api.core import notification_tasks, notification_templates
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.user import User
from tests.tenant_world import build_tenant

GOOGLE = "https://g.page/r/alpha-salon/review"


def _visit(client, a, start, status="completed"):
    body = {"client_id": a["client"]["id"], "specialist_id": a["owner"].id,
            "date_start": start.isoformat(), "date_end": (start + timedelta(hours=1)).isoformat(), "price": 100}
    r = client.post("/visits/", json=body, headers=a["headers"])
    assert r.status_code == 200, r.text
    if status != "planned":
        r = client.put(f"/visits/{r.json()['id']}", json={"status": status, "payment_method": "cash"},
                       headers=a["headers"])
        assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def salon(client, make_user, headers_for, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.invalid")
    monkeypatch.setattr(settings, "smtp_from", "notifications@example.com")
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070031")
    # the tenant's own visit must not clash with the visits these tests book in the last hours
    far = (utcnow() + timedelta(days=40)).replace(hour=10, minute=0, second=0, microsecond=0)
    moved = client.put(f"/visits/{a['visit']['id']}", headers=a["headers"],
                       json={"date_start": far.isoformat(), "date_end": (far + timedelta(hours=1)).isoformat()})
    assert moved.status_code == 200, moved.text
    r = client.put("/businesses/me/notification-settings", headers=a["headers"], json={
        "is_enabled": True, "review_requests_enabled": True, "google_review_url": GOOGLE})
    assert r.status_code == 200, r.text
    assert r.json()["review_requests_enabled"] is True and r.json()["google_review_url"] == GOOGLE
    return a


def _requests(db, business_id):
    db.expire_all()
    return db.query(NotificationOutbox).filter_by(business_id=business_id, kind="review_request").all()


def _token(db, row):
    message = notification_templates.render_outbox_notification(db, row)
    link = next(word for word in message.text.split() if "/review#token=" in word)
    return message, unquote(link.split("#token=")[1])


def test_the_google_link_must_be_a_web_address(client, salon):
    for bad in ("javascript:alert(1)", "http://", "not a link"):
        r = client.put("/businesses/me/notification-settings", headers=salon["headers"], json={"google_review_url": bad})
        assert r.status_code == 422, bad
    cleared = client.put("/businesses/me/notification-settings", headers=salon["headers"], json={"google_review_url": ""})
    assert cleared.status_code == 200 and cleared.json()["google_review_url"] is None


def test_a_completed_visit_gets_one_request_and_the_client_not_more_than_monthly(client, db, salon):
    bid = salon["business"]["id"]
    # one clock for the back-to-back visits: separate utcnow() calls drift apart under load and make them overlap
    now = utcnow().replace(second=0, microsecond=0)
    _visit(client, salon, now - timedelta(hours=4))
    _visit(client, salon, now - timedelta(hours=5), status="planned")
    assert notification_tasks.queue_review_requests() == 1
    assert notification_tasks.queue_review_requests() == 0
    rows = _requests(db, bid)
    assert len(rows) == 1 and rows[0].recipient == "alpha.client@example.com" and rows[0].channel == "email"

    # another visit of the same client a few hours later: no second request within 30 days
    _visit(client, salon, now - timedelta(hours=3))
    assert notification_tasks.queue_review_requests() == 0


def test_nothing_goes_out_while_the_salon_has_it_off(client, db, salon):
    client.put("/businesses/me/notification-settings", headers=salon["headers"], json={"review_requests_enabled": False})
    _visit(client, salon, (utcnow() - timedelta(hours=4)).replace(microsecond=0))
    assert notification_tasks.queue_review_requests() == 0


def test_nothing_goes_out_while_the_reviews_feature_is_off(client, db, salon):
    r = client.put("/businesses/me/features/reviews", json={"enabled": False}, headers=salon["headers"])
    assert r.status_code == 200, r.text
    _visit(client, salon, (utcnow() - timedelta(hours=4)).replace(microsecond=0))
    assert notification_tasks.queue_review_requests() == 0


def test_any_rating_gets_the_google_link_and_a_low_one_reaches_the_owner(client, db, salon):
    bid = salon["business"]["id"]
    _visit(client, salon, (utcnow() - timedelta(hours=4)).replace(microsecond=0))
    notification_tasks.queue_review_requests()
    message, token = _token(db, _requests(db, bid)[0])
    assert GOOGLE in message.text and "Alpha Salon" in message.subject + message.text

    page = client.get("/public/reviews", params={"token": token})
    assert page.status_code == 200, page.text
    assert page.json()["business_name"] == "Alpha Salon" and page.json()["google_review_url"] == GOOGLE
    assert page.json()["rating"] is None

    answered = client.post("/public/reviews", json={"token": token, "rating": 2, "comment": "Waited 40 minutes"})
    assert answered.status_code == 200, answered.text
    assert answered.json()["google_review_url"] == GOOGLE and answered.json()["rating"] == 2

    db.expire_all()
    low = db.query(NotificationOutbox).filter_by(business_id=bid, kind="review_low").all()
    assert len(low) == 1 and low[0].recipient == salon["owner"].email
    rendered = notification_templates.render_outbox_notification(db, low[0])
    assert "2/5" in rendered.text and "Waited 40 minutes" in rendered.text

    # changing the answer does not mail the owner twice
    client.post("/public/reviews", json={"token": token, "rating": 1, "comment": "Waited 40 minutes"})
    db.expire_all()
    assert db.query(NotificationOutbox).filter_by(business_id=bid, kind="review_low").count() == 1


def test_a_good_rating_stays_quiet(client, db, salon):
    bid = salon["business"]["id"]
    _visit(client, salon, (utcnow() - timedelta(hours=4)).replace(microsecond=0))
    notification_tasks.queue_review_requests()
    _message, token = _token(db, _requests(db, bid)[0])
    answered = client.post("/public/reviews", json={"token": token, "rating": 5})
    assert answered.status_code == 200 and answered.json()["google_review_url"] == GOOGLE
    db.expire_all()
    assert db.query(NotificationOutbox).filter_by(business_id=bid, kind="review_low").count() == 0


@pytest.mark.parametrize("body", [{"rating": 0}, {"rating": 6}, {"rating": 3, "comment": "x" * 2001}])
def test_bad_answers_and_tokens_are_refused(client, db, salon, body):
    _visit(client, salon, (utcnow() - timedelta(hours=4)).replace(microsecond=0))
    notification_tasks.queue_review_requests()
    _message, token = _token(db, _requests(db, salon["business"]["id"])[0])
    assert client.post("/public/reviews", json={"token": token, **body}).status_code == 422
    assert client.get("/public/reviews", params={"token": "x" * 40}).status_code == 400
    assert client.post("/public/reviews", json={"token": "x" * 40, "rating": 4}).status_code == 400


def test_the_owner_lists_ratings_and_filters_the_low_ones(client, db, make_user, headers_for, salon):
    bid = salon["business"]["id"]
    _visit(client, salon, (utcnow() - timedelta(hours=4)).replace(microsecond=0))
    notification_tasks.queue_review_requests()
    _message, token = _token(db, _requests(db, bid)[0])
    client.post("/public/reviews", json={"token": token, "rating": 3, "comment": "So-so"})

    listed = client.get("/businesses/me/reviews", headers=salon["headers"])
    assert listed.status_code == 200, listed.text
    [item] = listed.json()
    assert item["rating"] == 3 and item["comment"] == "So-so" and item["client_id"] == salon["client"]["id"]
    assert item["client_name"] and item["visit_id"] and item["answered_at"]
    assert len(client.get("/businesses/me/reviews", params={"low": True}, headers=salon["headers"]).json()) == 1

    other = build_tenant(client, make_user, headers_for, "Bravo", "+42070032")
    assert client.get("/businesses/me/reviews", headers=other["headers"]).json() == []
    employee = client.post("/employees/create-with-user", json={"full_name": "Review Staff",
                                                                "email": "review.staff@example.com"},
                           headers=salon["headers"]).json()
    staff = headers_for(db.get(User, employee["employee_user_id"]))
    assert client.get("/businesses/me/reviews", headers=staff).status_code == 403
