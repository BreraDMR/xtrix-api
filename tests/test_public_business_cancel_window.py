"""XT-1165: the booking page knows the salon's online cancel window before the guest confirms."""
from tests.test_public_booking_acceptance import _ok, _salon


def test_the_public_salon_tells_its_cancel_window(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, 'Window')
    assert _ok(client.get(f"/public/booking/{salon['slug']}"), 'salon')['cancel_window_hours'] == 24
    _ok(client.put(f"/businesses/{salon['business']['id']}", json={'cancel_window_hours': 48},
                   headers=salon['headers']), 'owner sets the window')
    assert _ok(client.get(f"/public/booking/{salon['slug']}"), 'salon')['cancel_window_hours'] == 48
