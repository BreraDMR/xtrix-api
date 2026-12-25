"""I5 (23.12): the salon's own GA4 and Meta Pixel ids for its public booking page.

Off by default. The ids go out with the public salon card only while the salon has the feature on; the page
loads the scripts only after the visitor agrees (web). Nothing about visitors is sent from the API.
"""
from tests.test_public_booking_acceptance import _ok, _salon

URL = "/businesses/me/web-analytics"


def _public(client, salon):
    return _ok(client.get(f"/public/booking/{salon['slug']}"), "public")


def test_off_by_default_and_not_on_the_public_card(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Gaoff")
    assert _ok(client.get(URL, headers=salon["headers"]), "get") == {
        "enabled": False, "ga4_id": None, "meta_pixel_id": None}
    assert _public(client, salon)["analytics"] is None


def test_owner_sets_ids_and_the_public_card_carries_them(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Gaon")
    saved = _ok(client.put(URL, json={"enabled": True, "ga4_id": " g-ab12cd34ef ", "meta_pixel_id": "123456789012345"},
                           headers=salon["headers"]), "put")
    assert saved == {"enabled": True, "ga4_id": "G-AB12CD34EF", "meta_pixel_id": "123456789012345"}
    assert _public(client, salon)["analytics"] == {"ga4_id": "G-AB12CD34EF",
                                                               "meta_pixel_id": "123456789012345"}

    # only one of them is fine; switching off hides both, the ids stay for later
    _ok(client.put(URL, json={"enabled": True, "ga4_id": None, "meta_pixel_id": "123456789012345"},
                   headers=salon["headers"]), "pixel only")
    assert _public(client, salon)["analytics"] == {"ga4_id": None, "meta_pixel_id": "123456789012345"}
    _ok(client.put(URL, json={"enabled": False, "ga4_id": "G-AB12CD34EF", "meta_pixel_id": "123456789012345"},
                   headers=salon["headers"]), "off")
    assert _public(client, salon)["analytics"] is None
    assert _ok(client.get(URL, headers=salon["headers"]), "get")["ga4_id"] == "G-AB12CD34EF"


def test_enabled_without_any_id_shows_nothing(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Gaempty")
    _ok(client.put(URL, json={"enabled": True, "ga4_id": None, "meta_pixel_id": None}, headers=salon["headers"]), "put")
    assert _public(client, salon)["analytics"] is None


def test_ids_are_checked(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Gabad")
    for body in ({"ga4_id": "UA-12345-1"}, {"ga4_id": "G-<script>"}, {"meta_pixel_id": "12ab"},
                 {"meta_pixel_id": "1" * 30}):
        response = client.put(URL, json={"enabled": True, "ga4_id": None, "meta_pixel_id": None, **body},
                              headers=salon["headers"])
        assert response.status_code == 422, body


def test_staff_cannot_read_or_change_it(client, make_user, headers_for, db):
    from app.db.models.user import User
    salon = _salon(client, make_user, headers_for, "Gastaff")
    staff = headers_for(db.get(User, salon["employee_id"]))
    assert client.get(URL, headers=staff).status_code == 403
    assert client.put(URL, json={"enabled": True, "ga4_id": None, "meta_pixel_id": None},
                      headers=staff).status_code == 403
