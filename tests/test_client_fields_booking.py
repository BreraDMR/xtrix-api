"""The salon's own client fields in the visit window and the online booking form (D1.4).

The owner marks a field "in the visit" and/or "in online booking". The booking form shows only
the latter; a guest's answers fill the card, but never overwrite what the salon already has.
"""
from app.db.models.client_field import ClientFieldValue
from app.db.models.visit import Visit
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok, _salon

BASE = "/businesses/me/client-fields"


def _fields(client, salon):
    h = salon["headers"]
    skin = _ok_created(client.post(BASE, json={"label": "Skin type", "kind": "select", "options": ["dry", "oily"],
                                               "required": True, "in_booking": True}, headers=h))
    notes = _ok_created(client.post(BASE, json={"label": "Staff notes", "kind": "text", "in_visit": True}, headers=h))
    return skin, notes


def _ok_created(r):
    assert r.status_code == 201, r.text
    return r.json()


def test_the_flags_are_saved_and_off_by_default(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Flags")
    skin, notes = _fields(client, salon)
    assert (skin["in_booking"], skin["in_visit"]) == (True, False)
    assert (notes["in_booking"], notes["in_visit"]) == (False, True)
    plain = _ok_created(client.post(BASE, json={"label": "Plain", "kind": "text"}, headers=salon["headers"]))
    assert (plain["in_booking"], plain["in_visit"]) == (False, False)


def test_the_booking_form_shows_only_booking_fields(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Form")
    skin, notes = _fields(client, salon)
    card = _ok(client.get(f"/public/booking/{salon['slug']}"), "card")
    assert card["fields"] == [{"id": skin["id"], "label": "Skin type", "kind": "select", "options": ["dry", "oily"],
                               "required": True}]


def test_a_guest_answers_and_the_card_keeps_it(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Answer")
    skin, notes = _fields(client, salon)
    start, _day = _local_utc()
    missing = _book(client, salon, _body(salon, start, "fields-missing-1"))
    assert missing.status_code == 422
    wrong = _book(client, salon, _body(salon, start, "fields-wrong-01", fields={str(skin["id"]): "wet"}))
    assert wrong.status_code == 422
    hidden = _book(client, salon, _body(salon, start, "fields-hidden-1",
                                        fields={str(skin["id"]): "dry", str(notes["id"]): "x"}))
    assert hidden.status_code == 422
    booked = _ok(_book(client, salon, _body(salon, start, "fields-ok-0001", fields={str(skin["id"]): "dry"})), "book")
    client_id = db.get(Visit, booked["id"]).client_id
    stored = db.query(ClientFieldValue).filter(ClientFieldValue.client_id == client_id).one()
    assert (stored.field_id, stored.value) == (skin["id"], "dry")


def test_a_guest_never_overwrites_what_the_salon_has(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Keep")
    skin, notes = _fields(client, salon)
    start, _day = _local_utc()
    first = _ok(_book(client, salon, _body(salon, start, "fields-keep-01", fields={str(skin["id"]): "dry"})), "book")
    client_id = db.get(Visit, first["id"]).client_id
    later, _ = _local_utc(days_ahead=6)
    _ok(_book(client, salon, _body(salon, later, "fields-keep-02", fields={str(skin["id"]): "oily"})), "book")
    db.expire_all()
    stored = db.query(ClientFieldValue).filter(ClientFieldValue.client_id == client_id).one()
    assert stored.value == "dry"
