"""XT-1165: the booking page knows the salon's online cancel window before the guest confirms."""
from app.db.models.business import Business
from tests.test_public_booking_acceptance import _ok, _salon


def test_the_public_salon_tells_its_cancel_window(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, 'Window')
    assert _ok(client.get(f"/public/booking/{salon['slug']}"), 'salon')['cancel_window_hours'] == 24
    db.get(Business, salon['business']['id']).cancel_window_hours = 48
    db.commit()
    assert _ok(client.get(f"/public/booking/{salon['slug']}"), 'salon')['cancel_window_hours'] == 48
