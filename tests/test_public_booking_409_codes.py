"""W74: every 409 of public booking says which one it is (BK review, limit 2: "409 without a code").

The booking page offers "choose another time" only when the time is really gone; a changed body
under the same key, or the same request still being saved, need a different answer.
"""
from app.api.core import public_booking_service as booking_service
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok, _salon


def _code(response):
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["message"]
    return (error.get("detail") or {}).get("code") if isinstance(error.get("detail"), dict) else error.get("code")


def test_a_taken_time_is_slot_unavailable(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Codeslot")
    start, _day = _local_utc()
    _ok(_book(client, salon, _body(salon, start, "code-key-0001")), "first")
    assert _code(_book(client, salon, _body(salon, start, "code-key-0002", full_name="Other Guest",
                                            email="other@example.com"))) == "slot_unavailable"


def test_a_changed_body_under_the_same_key_is_a_request_conflict(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Codekey")
    start, _day = _local_utc()
    body = _body(salon, start, "code-key-0003")
    _ok(_book(client, salon, body), "first")
    assert _code(_book(client, salon, dict(body, full_name="Someone Else"))) == "booking_request_conflict"


def test_a_request_still_being_saved_is_in_progress(client, make_user, headers_for, monkeypatch):
    salon = _salon(client, make_user, headers_for, "Codewait")
    start, _day = _local_utc()

    def busy(*args, **kwargs):
        raise booking_service.RequestInProgress()

    monkeypatch.setattr(booking_service, "submit_booking", busy)
    assert _code(_book(client, salon, _body(salon, start, "code-key-0004"))) == "booking_in_progress"
