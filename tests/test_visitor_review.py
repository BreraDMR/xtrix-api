"""W46: the visitor rates a completed visit from the cabinet or the app.

Until now a visit could be rated only behind the D9 email link. A visitor with a grant for the visit rates it 1-5
with a comment while the salon collects ratings (the `reviews` feature and its review requests switch) and for
30 days after the visit; the rating can be changed in that time. A low rating mails the owner once, like the link;
a visit rated in the cabinet gets no email request later. Someone else's visit is the same 404 as a missing one.
"""
from datetime import timedelta

import pytest

from app.api.core import visit_reviews
from app.api.core.clock import utcnow
from app.db.models.business import Business
from app.db.models.business_feature import BusinessFeature
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.notification_settings import NotificationSettings
from app.db.models.visit import Visit
from app.db.models.visit_review import VisitReview
from tests import test_visitor_history as base
from tests.test_visitor_history_api import access, private

world = base.world
GOOGLE = "https://g.page/r/salon-a/review"


@pytest.fixture
def rated_world(db, world):
    done = db.get(Visit, world["a2"])
    done.date_start = utcnow() - timedelta(days=1, hours=1)
    done.date_end = utcnow() - timedelta(days=1)
    db.get(Business, world["a"]).owner_user_id = world["staff_a"]
    db.add(NotificationSettings(business_id=world["a"], is_enabled=True, channel="email",
                                review_requests_enabled=True, google_review_url=GOOGLE))
    db.commit()
    return world


def _get(client, headers, visit_id):
    return client.get(f"/visitor/visits/{visit_id}/review", headers=headers)


def _put(client, headers, visit_id, rating, comment=None):
    return client.put(f"/visitor/visits/{visit_id}/review", headers=headers,
                      json={"rating": rating, "comment": comment})


def test_the_visitor_rates_a_completed_visit_and_can_change_it(client, db, rated_world):
    headers, *_ = access(db, rated_world)
    base.grant(db, rated_world)
    db.commit()
    state = _get(client, headers, rated_world["a2"])
    private(state, 200)
    assert state.json() == {"available": True, "rating": None, "comment": None, "google_review_url": GOOGLE}
    saved = _put(client, headers, rated_world["a2"], 5, "  Lovely  ")
    private(saved, 200)
    assert saved.json() == {"available": True, "rating": 5, "comment": "Lovely", "google_review_url": GOOGLE}
    assert _put(client, headers, rated_world["a2"], 4).json()["rating"] == 4
    review = db.query(VisitReview).one()
    assert (review.visit_id, review.client_id, review.rating, review.comment) == (
        rated_world["a2"], rated_world["client"], 4, None)
    assert review.answered_at is not None and review.token_digest is None
    # the salon sees it in its list; the email request is not queued for a rated visit
    assert [row["rating"] for row in visit_reviews.salon_list(db, rated_world["a"])] == [4]
    assert visit_reviews.queue_requests(db, now=utcnow() + timedelta(hours=1)) == 0


def test_a_low_rating_mails_the_owner_once(client, db, rated_world):
    headers, *_ = access(db, rated_world)
    base.grant(db, rated_world)
    db.commit()
    _put(client, headers, rated_world["a2"], 2, "Late")
    _put(client, headers, rated_world["a2"], 1, "Very late")
    low = db.query(NotificationOutbox).filter(NotificationOutbox.kind == visit_reviews.LOW_KIND).all()
    assert [row.recipient for row in low] == ["staff.a@example.com"]


def test_the_answer_from_the_email_link_shows_in_the_cabinet(client, db, rated_world):
    headers, *_ = access(db, rated_world)
    base.grant(db, rated_world)
    db.add(VisitReview(business_id=rated_world["a"], client_id=rated_world["client"], visit_id=rated_world["a2"],
                       token_digest="d" * 64, rating=3, comment="Fine", answered_at=utcnow()))
    db.commit()
    assert _get(client, headers, rated_world["a2"]).json()["rating"] == 3
    assert _put(client, headers, rated_world["a2"], 5).json()["rating"] == 5
    assert db.query(VisitReview).count() == 1


def test_no_rating_for_a_visit_ahead_too_old_or_when_the_salon_does_not_collect(client, db, rated_world):
    headers, *_ = access(db, rated_world)
    base.grant(db, rated_world)
    db.commit()
    closed = {"available": False, "rating": None, "comment": None, "google_review_url": None}
    assert _get(client, headers, rated_world["a1"]).json() == closed
    refused = _put(client, headers, rated_world["a1"], 5)
    assert refused.status_code == 409 and refused.json()["error"]["detail"]["code"] == "visitor_review_unavailable"
    done = db.get(Visit, rated_world["a2"])
    done.date_end = utcnow() - timedelta(days=31)
    db.commit()
    assert _get(client, headers, rated_world["a2"]).json() == closed
    done.date_end = utcnow() - timedelta(days=1)
    db.query(NotificationSettings).one().review_requests_enabled = False
    db.commit()
    assert _get(client, headers, rated_world["a2"]).json() == closed
    db.query(NotificationSettings).one().review_requests_enabled = True
    db.add(BusinessFeature(business_id=rated_world["a"], key="reviews", enabled=False, config={}))
    db.commit()
    assert _get(client, headers, rated_world["a2"]).json() == closed
    assert _put(client, headers, rated_world["a2"], 5).status_code == 409
    assert db.query(VisitReview).count() == 0


def test_a_past_rating_stays_visible_after_the_window(client, db, rated_world):
    headers, *_ = access(db, rated_world)
    base.grant(db, rated_world)
    db.commit()
    _put(client, headers, rated_world["a2"], 4, "Good")
    db.get(Visit, rated_world["a2"]).date_end = utcnow() - timedelta(days=40)
    db.commit()
    assert _get(client, headers, rated_world["a2"]).json() == {
        "available": False, "rating": 4, "comment": "Good", "google_review_url": None}
    assert _put(client, headers, rated_world["a2"], 1).status_code == 409


def test_someone_elses_or_a_deleted_salons_visit_is_just_missing(client, db, rated_world):
    headers, *_ = access(db, rated_world)
    base.grant(db, rated_world, visit=rated_world["a1"])
    db.commit()
    for key in ("a2", "a_other", "b1"):
        assert _get(client, headers, rated_world[key]).status_code == 404
        assert _put(client, headers, rated_world[key], 5).status_code == 404
    base.grant(db, rated_world)
    db.get(Business, rated_world["a"]).deleted_at = utcnow()
    db.commit()
    assert _put(client, headers, rated_world["a2"], 5).status_code in (404, 409)
    assert db.query(VisitReview).count() == 0


def test_a_rating_out_of_range_is_rejected(client, db, rated_world):
    headers, *_ = access(db, rated_world)
    base.grant(db, rated_world)
    db.commit()
    for rating in (0, 6):
        assert _put(client, headers, rated_world["a2"], rating).status_code == 422
    assert _put(client, headers, rated_world["a2"], 5, "x" * 2001).status_code == 422
