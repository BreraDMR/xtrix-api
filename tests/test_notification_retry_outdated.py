"""W71: a manual retry never resends a visit message the visit has outgrown (MSG review, limits 3 and 4).

"Booking created" with the old time after a move, a reminder for a visit that has begun, a
cancellation for a visit that is planned again — the delivery log refuses to retry them and says so.
A client's sign-in link is transactional: the worker sends it with the salon's switch off, so a
retry must not be refused for that switch either.
"""
from datetime import timedelta

from app.api.core.client_portal_email import KIND as CLIENT_PORTAL_KIND
from app.api.core.clock import utcnow
from app.api.core.notification_outbox import enqueue_notification
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visit import Visit
from tests.test_notification_acceptance import _booked_visit, _deliver, _enable, capture  # noqa: F401
from tests.test_public_booking_acceptance import _ok, _salon


def _log(client, salon):
    return _ok(client.get("/businesses/me/notification-deliveries", params={"per_page": 100},
                          headers=salon["headers"]), "log")["items"]


def _fail(db, row_id):
    row = db.get(NotificationOutbox, row_id)
    db.refresh(row)
    row.status, row.last_error, row.provider_message_id = "failed", "smtp_error:SMTPServerDisconnected", None
    db.commit()
    return row


def _retry(client, salon, row_id):
    return client.post(f"/businesses/me/notification-deliveries/{row_id}/retry", headers=salon["headers"])


def _row(db, visit_id, kind):
    db.expire_all()
    return (db.query(NotificationOutbox)
            .filter(NotificationOutbox.visit_id == visit_id, NotificationOutbox.kind == kind)
            .order_by(NotificationOutbox.id).first())


def _move(db, visit, hours):
    db.expire_all()
    row = db.get(Visit, visit.id)
    row.date_start += timedelta(hours=hours)
    row.date_end += timedelta(hours=hours)
    db.commit()


def test_a_failed_booking_mail_is_retried_while_the_visit_is_as_it_was(client, db, make_user, headers_for, capture):  # noqa: F811
    salon = _salon(client, make_user, headers_for, "Retryok")
    _enable(client, salon)
    _booked, visit = _booked_visit(client, db, salon)
    _deliver()
    created = _fail(db, _row(db, visit.id, "booking_created").id)

    item = next(i for i in _log(client, salon) if i["id"] == created.id)
    assert item["retryable"] is True
    assert _ok(_retry(client, salon, created.id), "retry")["status"] == "pending"


def test_booking_created_with_the_old_time_is_not_retried_after_a_move(client, db, make_user, headers_for, capture):  # noqa: F811
    salon = _salon(client, make_user, headers_for, "Retrymove")
    _enable(client, salon)
    _booked, visit = _booked_visit(client, db, salon)
    _deliver()
    created = _fail(db, _row(db, visit.id, "booking_created").id)
    _move(db, visit, 2)

    item = next(i for i in _log(client, salon) if i["id"] == created.id)
    assert item["retryable"] is False
    response = _retry(client, salon, created.id)
    assert response.status_code == 409
    assert "changed" in response.text.lower()
    db.expire_all()
    assert db.get(NotificationOutbox, created.id).status == "failed"


def test_cancelled_or_started_visits_get_no_retried_booking_mail(client, db, make_user, headers_for, capture):  # noqa: F811
    salon = _salon(client, make_user, headers_for, "Retrygone")
    _enable(client, salon)
    _booked, visit = _booked_visit(client, db, salon)
    _deliver()
    created = _fail(db, _row(db, visit.id, "booking_created").id)

    db.expire_all()
    row = db.get(Visit, visit.id)
    row.status = "cancelled"
    db.commit()
    assert _retry(client, salon, created.id).status_code == 409

    # planned again, but its time is already in the past
    row = db.get(Visit, visit.id)
    db.refresh(row)
    length = row.date_end - row.date_start
    row.status = "planned"
    row.date_start = utcnow() - timedelta(minutes=10)
    row.date_end = row.date_start + length
    db.commit()
    created = _fail(db, created.id)
    created.payload = {**created.payload, "start": row.date_start.isoformat()}
    db.commit()
    assert _retry(client, salon, created.id).status_code == 409


def test_a_reminder_is_not_retried_once_the_visit_has_begun_or_moved(client, db, make_user, headers_for, capture):  # noqa: F811
    salon = _salon(client, make_user, headers_for, "Retryremind")
    _enable(client, salon)
    _booked, visit = _booked_visit(client, db, salon)
    _deliver()
    reminder = _fail(db, _row(db, visit.id, "booking_reminder").id)
    assert _ok(_retry(client, salon, reminder.id), "retry")["status"] == "pending"

    reminder = _fail(db, reminder.id)
    _move(db, visit, 3)
    assert _retry(client, salon, reminder.id).status_code == 409
    assert next(i for i in _log(client, salon) if i["id"] == reminder.id)["retryable"] is False


def test_a_cancellation_is_not_retried_for_a_visit_that_is_planned_again(client, db, make_user, headers_for, capture):  # noqa: F811
    salon = _salon(client, make_user, headers_for, "Retrycancel")
    _enable(client, salon)
    _booked, visit = _booked_visit(client, db, salon)
    row = enqueue_notification(
        db, event_key=f"visit:{visit.id}:cancelled:test", kind="booking_cancelled", recipient="guest@example.com",
        business_id=salon["business"]["id"], visit_id=visit.id, payload={"visit_id": visit.id},
    )
    db.commit()
    db.expire_all()
    cancelled = db.get(Visit, visit.id)
    cancelled.status = "cancelled"
    db.commit()
    row = _fail(db, row.id)
    assert _ok(_retry(client, salon, row.id), "retry")["status"] == "pending"

    row = _fail(db, row.id)
    cancelled = db.get(Visit, visit.id)
    db.refresh(cancelled)
    cancelled.status = "planned"
    db.commit()
    assert _retry(client, salon, row.id).status_code == 409


def test_a_client_sign_in_link_is_retried_with_salon_notifications_off(client, db, make_user, headers_for, capture):  # noqa: F811
    salon = _salon(client, make_user, headers_for, "Retryportal")
    _ok(client.put("/businesses/me/notification-settings", json={"is_enabled": False},
                   headers=salon["headers"]), "disable")
    row = enqueue_notification(
        db, event_key="client-portal:test:1", kind=CLIENT_PORTAL_KIND, recipient="guest@example.com",
        business_id=salon["business"]["id"], payload={},
    )
    db.commit()
    row = _fail(db, row.id)
    assert _ok(_retry(client, salon, row.id), "retry")["status"] == "pending"

    # an ordinary salon message still waits for the switch
    other = enqueue_notification(
        db, event_key="salon:test:1", kind="booking_created", recipient="guest@example.com",
        business_id=salon["business"]["id"], payload={},
    )
    db.commit()
    other = _fail(db, other.id)
    assert _retry(client, salon, other.id).status_code == 409
