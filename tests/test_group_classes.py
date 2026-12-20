"""H5: group classes - a service with seats; several clients share one session of one master.

A session is the service, the master and the start. Visits of the same session may overlap;
anything else of that master still may not. A group service is booked on its own, not in a chain.
"""
from datetime import timedelta

from app.db.models.visit import Visit
from tests.test_four_hands import _at, _iso
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok
from tests.test_public_booking_any_master import _two_masters


def _yoga(client, salon, seats=3):
    owner = salon["owner"].id
    _ok(client.put("/businesses/me/features/group_classes", headers=salon["headers"], json={"enabled": True}), "switch")
    return _ok(client.post("/services/", headers=salon["headers"], json={
        "name": "Yoga", "duration_minutes": 60, "price": 200, "capacity": seats,
        "specialist_id": owner, "specialist_ids": [owner],
    }), "yoga")


def _crm(client, salon, start, service_id, phone, items=None):
    guest = _ok(client.post("/clients/", json={"full_name": f"Guest {phone}", "contact_phone": phone},
                            headers=salon["headers"]), "client")
    owner = salon["owner"].id
    return client.post("/visits/", headers=salon["headers"], json={
        "client_id": guest["id"], "specialist_id": owner, "service_id": service_id, "date_start": start,
        "items": items or [{"service_id": service_id, "specialist_id": owner}],
    })


def _starts(client, salon, service_id, day):
    slots = _ok(client.get(f"/public/booking/{salon['slug']}/slots", params={
        "service_id": service_id, "staff_id": salon["owner"].id, "date_from": day.isoformat()}), "slots")
    return {slot["start"] for d in slots["days"] for slot in d["slots"]}


def test_a_service_keeps_its_seats(client, make_user, headers_for):
    salon = _two_masters(client, make_user, headers_for, "Seats")
    yoga = _yoga(client, salon)
    assert yoga["capacity"] == 3
    assert _ok(client.get(f"/services/{salon['service']['id']}", headers=salon["headers"]), "cut")["capacity"] == 1
    changed = _ok(client.put(f"/services/{yoga['id']}", headers=salon["headers"], json={"capacity": 5}), "update")
    assert changed["capacity"] == 5


def test_crm_fills_a_session_up_to_its_seats(client, make_user, headers_for):
    salon = _two_masters(client, make_user, headers_for, "Class")
    yoga = _yoga(client, salon)
    noon, _day = _local_utc(hour=12)
    for n in range(3):
        _ok(_crm(client, salon, noon, yoga["id"], f"+42070070000{n}"), f"seat {n}")
    full = _crm(client, salon, noon, yoga["id"], "+420700700009")
    assert full.status_code == 409, full.text
    assert full.json()["error"]["detail"]["code"] == "group_full"
    # the master is still busy for anything else at that time, another session included
    cut = _crm(client, salon, noon, salon["service"]["id"], "+420700700010")
    assert cut.status_code == 409, cut.text
    half = _crm(client, salon, _iso(_at(noon) + timedelta(minutes=30)), yoga["id"], "+420700700011")
    assert half.status_code == 409, half.text


def test_a_group_service_is_booked_on_its_own(client, make_user, headers_for):
    salon = _two_masters(client, make_user, headers_for, "Alone")
    yoga = _yoga(client, salon)
    noon, _day = _local_utc(hour=12)
    owner = salon["owner"].id
    chain = _crm(client, salon, noon, yoga["id"], "+420700700020", items=[
        {"service_id": yoga["id"], "specialist_id": owner},
        {"service_id": salon["service"]["id"], "specialist_id": owner},
    ])
    assert chain.status_code == 422, chain.text
    assert chain.json()["error"]["detail"]["code"] == "group_alone"


def test_online_guests_join_a_session_until_it_is_full(client, make_user, headers_for, db):
    salon = _two_masters(client, make_user, headers_for, "Join")
    yoga = _yoga(client, salon, seats=2)
    noon, day = _local_utc(hour=12)
    half = _iso(_at(noon) + timedelta(minutes=30))
    assert noon in _starts(client, salon, yoga["id"], day)
    first = _ok(_book(client, salon, _body(salon, noon, "join-one-1", service_id=yoga["id"])), "first")
    # one seat left at noon; nothing else overlapping that session
    starts = _starts(client, salon, yoga["id"], day)
    assert noon in starts and half not in starts
    second = _ok(_book(client, salon, _body(salon, noon, "join-two-1", service_id=yoga["id"],
                                            email="two@example.com")), "second")
    assert first["start"] == second["start"] and first["id"] != second["id"]
    assert noon not in _starts(client, salon, yoga["id"], day)
    third = _book(client, salon, _body(salon, noon, "join-three-1", service_id=yoga["id"], email="three@example.com"))
    assert third.status_code == 409, third.text

    # a guest moves out of the session into a free time; the seat opens again
    from app.api.core.booking_manage_access import issue_token
    raw, _ = issue_token(db, db.get(Visit, second["id"]))
    later = _iso(_at(noon) + timedelta(hours=3))
    _ok(client.post("/public/booking-management/reschedule", headers={"X-Booking-Token": raw},
                    json={"start": later}), "move")
    assert noon in _starts(client, salon, yoga["id"], day)


def test_a_session_takes_its_room_once(client, make_user, headers_for):
    salon = _two_masters(client, make_user, headers_for, "Studio")
    yoga = _yoga(client, salon)
    room = client.post("/businesses/me/resources", headers=salon["headers"], json={
        "name": "Studio", "quantity": 1, "service_ids": [yoga["id"]]})
    assert room.status_code == 201, room.text
    noon, _day = _local_utc(hour=12)
    for n in range(3):
        _ok(_crm(client, salon, noon, yoga["id"], f"+42070070003{n}"), f"seat {n}")
