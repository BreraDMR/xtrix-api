"""H5: the salon's resources (rooms, equipment) and how many visits may use them at once.

A resource has a quantity; each service linked to it takes one unit for the time of its item
(buffers included). Neither the CRM, nor online booking, nor a guest's move may go over it.
"""
from datetime import timedelta

from app.db.models.user import User
from app.db.models.visit import Visit
from tests.test_four_hands import _at, _iso
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok
from tests.test_public_booking_any_master import _two_masters


def _resource(client, salon, name="Cabinet", quantity=1, services=None):
    return client.post("/businesses/me/resources", headers=salon["headers"], json={
        "name": name, "quantity": quantity,
        "service_ids": services if services is not None else [salon["service"]["id"]],
    })


def _made(response):
    assert response.status_code == 201, response.text
    return response.json()


def _crm(client, salon, start, staff_id, phone):
    guest = _ok(client.post("/clients/", json={"full_name": f"Guest {phone}", "contact_phone": phone},
                            headers=salon["headers"]), "client")
    return client.post("/visits/", headers=salon["headers"], json={
        "client_id": guest["id"], "specialist_id": staff_id, "service_id": salon["service"]["id"],
        "date_start": start, "items": [{"service_id": salon["service"]["id"], "specialist_id": staff_id}],
    })


def _slot_starts(client, salon, day, staff_id=None):
    params = {"service_id": salon["service"]["id"], "date_from": day.isoformat()}
    if staff_id:
        params["staff_id"] = staff_id
    slots = _ok(client.get(f"/public/booking/{salon['slug']}/slots", params=params), "slots")
    return {slot["start"] for d in slots["days"] for slot in d["slots"]}


def test_the_owner_keeps_the_list_and_everyone_reads_it(client, make_user, headers_for, db):
    salon = _two_masters(client, make_user, headers_for, "Rooms")
    made = _resource(client, salon, quantity=2)
    assert made.status_code == 201, made.text
    room = made.json()
    assert room["name"] == "Cabinet" and room["quantity"] == 2 and room["service_ids"] == [salon["service"]["id"]]
    master = headers_for(db.get(User, salon["employee_id"]))
    assert [r["id"] for r in _ok(client.get("/businesses/me/resources", headers=master), "list")] == [room["id"]]
    assert _resource(client, {**salon, "headers": master}).status_code == 403
    changed = _ok(client.put(f"/businesses/me/resources/{room['id']}", headers=salon["headers"],
                             json={"name": "Room 1", "quantity": 1, "service_ids": []}), "update")
    assert changed["name"] == "Room 1" and changed["service_ids"] == []
    assert client.delete(f"/businesses/me/resources/{room['id']}", headers=salon["headers"]).status_code == 204
    assert _ok(client.get("/businesses/me/resources", headers=salon["headers"]), "after") == []


def test_a_service_of_another_salon_cannot_be_linked(client, make_user, headers_for):
    a = _two_masters(client, make_user, headers_for, "Mine")
    b = _two_masters(client, make_user, headers_for, "Theirs")
    foreign = _resource(client, a, services=[b["service"]["id"]])
    assert foreign.status_code == 404, foreign.text
    bad = _resource(client, a, quantity=0)
    assert bad.status_code == 422


def test_crm_visits_never_go_over_the_quantity(client, make_user, headers_for):
    salon = _two_masters(client, make_user, headers_for, "Busy")
    owner, employee = salon["owner"].id, salon["employee_id"]
    room = _made(_resource(client, salon))
    noon, _day = _local_utc(hour=12)
    _ok(_crm(client, salon, noon, owner, "+420700600001"), "first")
    # the employee is free, the only cabinet is not
    second = _crm(client, salon, noon, employee, "+420700600002")
    assert second.status_code == 409, second.text
    assert second.json()["error"]["detail"]["code"] == "resource_busy"
    # a second cabinet makes room for one more, not for a third
    _ok(client.put(f"/businesses/me/resources/{room['id']}", headers=salon["headers"],
                   json={"name": "Cabinet", "quantity": 2, "service_ids": [salon["service"]["id"]]}), "two")
    _ok(_crm(client, salon, noon, employee, "+420700600003"), "second fits now")
    half, _ = _local_utc(hour=12)
    third = _crm(client, salon, _iso(_at(half) + timedelta(minutes=30)), owner, "+420700600004")
    assert third.status_code == 409, third.text


def test_online_slots_and_booking_respect_the_resource(client, make_user, headers_for, db):
    salon = _two_masters(client, make_user, headers_for, "Online")
    owner, employee = salon["owner"].id, salon["employee_id"]
    _made(_resource(client, salon))
    noon, day = _local_utc(hour=12)
    two, _ = _local_utc(hour=14)
    assert noon in _slot_starts(client, salon, day, employee)
    _ok(_book(client, salon, _body(salon, noon, "online-res-1")), "owner at noon")
    # the employee is free at noon, but the cabinet is taken
    starts = _slot_starts(client, salon, day, employee)
    assert noon not in starts and two in starts
    assert noon not in _slot_starts(client, salon, day)
    late = _book(client, salon, _body(salon, noon, "online-res-2", staff_id=employee, email="x@example.com"))
    assert late.status_code == 409, late.text

    # a guest can't move their booking into a time the cabinet is taken either
    other = _ok(_book(client, salon, _body(salon, two, "online-res-3", staff_id=employee, email="y@example.com")), "2pm")
    from app.api.core.booking_manage_access import issue_token
    raw, _ = issue_token(db, db.get(Visit, other["id"]))
    moved = client.post("/public/booking-management/reschedule", headers={"X-Booking-Token": raw},
                        json={"start": noon})
    assert moved.status_code == 409, moved.text


def test_an_archived_resource_limits_nothing(client, make_user, headers_for):
    salon = _two_masters(client, make_user, headers_for, "Gone")
    room = _made(_resource(client, salon))
    noon, _day = _local_utc(hour=12)
    _ok(_crm(client, salon, noon, salon["owner"].id, "+420700600011"), "first")
    assert client.delete(f"/businesses/me/resources/{room['id']}", headers=salon["headers"]).status_code == 204
    _ok(_crm(client, salon, noon, salon["employee_id"], "+420700600012"), "second after archive")
