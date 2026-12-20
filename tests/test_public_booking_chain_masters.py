"""H4: an online chain of services where each service has its own master (or "any").

The items still run back to back as one visit; each item is checked against its own master's
hours, blocks and visits, and "any" takes the least loaded master who does that service and is
free for that item.
"""
from urllib.parse import urlsplit

from app.db.models.user import User
from app.db.models.visit_item import VisitItem
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok, _visits
from tests.test_public_booking_any_master import _two_masters


def _with_colour(client, make_user, headers_for, name):
    """Two masters 09-17; the cut is done by both, the 30-minute colour only by the employee."""
    salon = _two_masters(client, make_user, headers_for, name)
    salon["colour"] = _ok(client.post("/services/", json={
        "name": f"{name} Colour", "duration_minutes": 30, "price": 300,
        "specialist_id": salon["employee_id"], "specialist_ids": [salon["employee_id"]],
    }, headers=salon["headers"]), "colour")
    return salon


def _chain(salon, start, key, staff_ids, **extra):
    body = _body(salon, start, key, **extra)
    body.pop("service_id")
    body.pop("staff_id")
    body["service_ids"] = [salon["service"]["id"], salon["colour"]["id"]]
    body["staff_ids"] = staff_ids
    return body


def _chain_slots(client, salon, day, staff_ids):
    return _ok(client.get(f"/public/booking/{salon['slug']}/chain-slots", params={
        "service_ids": [salon["service"]["id"], salon["colour"]["id"]],
        "staff_ids": staff_ids, "date_from": day.isoformat(),
    }), "chain slots")


def _slot(slots, start):
    found = [slot for d in slots["days"] for slot in d["slots"] if slot["start"] == start]
    return found[0] if found else None


def test_a_chain_with_a_master_per_service_is_one_visit(client, make_user, headers_for, db):
    salon = _with_colour(client, make_user, headers_for, "Relay")
    owner, employee = salon["owner"].id, salon["employee_id"]
    noon, _day = _local_utc(hour=12)
    booked = _ok(_book(client, salon, _chain(salon, noon, "relay-one-1", [owner, employee])), "chain")
    assert [item["staff_id"] for item in booked["items"]] == [owner, employee]
    assert booked["items"][0]["end"] == booked["items"][1]["start"]
    assert booked["staff_id"] == owner
    visits = _visits(db, salon["business"]["id"])
    assert len(visits) == 1
    items = db.query(VisitItem).filter(VisitItem.visit_id == visits[0].id).order_by(VisitItem.position).all()
    assert [item.specialist_id for item in items] == [owner, employee]


def test_chain_slots_check_each_item_against_its_own_master(client, make_user, headers_for):
    salon = _with_colour(client, make_user, headers_for, "Hands")
    owner, employee = salon["owner"].id, salon["employee_id"]
    eleven, day = _local_utc(hour=11)
    noon, _ = _local_utc(hour=12)
    one, _ = _local_utc(hour=13)
    # the employee is busy 13:00-14:00, so a cut at 12:00 can't be followed by their colour at 13:00
    _ok(_book(client, salon, _body(salon, one, "hands-busy-1", staff_id=employee, email="b@example.com")), "busy")
    slots = _chain_slots(client, salon, day, [owner, employee])
    assert _slot(slots, noon) is None
    at_eleven = _slot(slots, eleven)
    assert at_eleven == {"start": eleven, "staff_id": owner, "staff_ids": [owner, employee]}
    late = _book(client, salon, _chain(salon, noon, "hands-late-1", [owner, employee]))
    assert late.status_code == 409, late.text


def test_any_master_per_item_keeps_to_who_does_the_service(client, make_user, headers_for, db):
    salon = _with_colour(client, make_user, headers_for, "Mixed")
    owner, employee = salon["owner"].id, salon["employee_id"]
    ten, day = _local_utc(hour=10)
    # nobody booked: the cut goes to the lower id, the colour only the employee does
    assert _slot(_chain_slots(client, salon, day, [0, 0]), ten)["staff_ids"] == [owner, employee]
    booked = _ok(_book(client, salon, _chain(salon, ten, "mixed-any-1", [None, None])), "any chain")
    assert [item["staff_id"] for item in booked["items"]] == [owner, employee]
    # the owner has 60 booked minutes that day, the employee 30: the cut at 9:00 goes to the employee,
    # who also does the colour right after it
    nine, _ = _local_utc(hour=9)
    early = _ok(_book(client, salon, _chain(salon, nine, "mixed-any-2", [None, None], email="c@example.com")), "9")
    assert [item["staff_id"] for item in early["items"]] == [employee, employee]
    # at 10:00 the owner has the cut and the employee the 10:00 colour: nobody is left for the cut
    assert _slot(_chain_slots(client, salon, day, [0, 0]), ten) is None
    full = _book(client, salon, _chain(salon, ten, "mixed-any-3", [None, None], email="d@example.com"))
    assert full.status_code == 409, full.text
    assert len(_visits(db, salon["business"]["id"])) == 2


def test_a_named_master_must_do_that_service(client, make_user, headers_for):
    salon = _with_colour(client, make_user, headers_for, "Wrong")
    start, _day = _local_utc(hour=10)
    # the owner doesn't do the colour
    wrong = _book(client, salon, _chain(salon, start, "wrong-one-1", [salon["employee_id"], salon["owner"].id]))
    assert wrong.status_code == 404, wrong.text


def test_staff_ids_follow_the_services(client, make_user, headers_for):
    salon = _with_colour(client, make_user, headers_for, "Shape")
    start, _day = _local_utc(hour=10)
    owner = salon["owner"].id
    short = _book(client, salon, _chain(salon, start, "shape-short-1", [owner]))
    assert short.status_code == 422, short.text
    both = _chain(salon, start, "shape-both-1", [owner, salon["employee_id"]])
    both["staff_id"] = owner
    assert _book(client, salon, both).status_code == 422
    single = _body(salon, start, "shape-single-1")
    single["staff_ids"] = [owner]
    assert _book(client, salon, single).status_code == 422


def test_the_second_master_sees_their_part_in_the_calendar_link(client, make_user, headers_for, db):
    salon = _with_colour(client, make_user, headers_for, "Feed")
    owner, employee = salon["owner"].id, salon["employee_id"]
    noon, _day = _local_utc(hour=12)
    booked = _ok(_book(client, salon, _chain(salon, noon, "feed-one-1", [owner, employee])), "chain")
    master = db.get(User, employee)
    url = _ok(client.post("/users/me/calendar-feed", headers=headers_for(master)), "feed")["url"]
    text = client.get(urlsplit(url).path).text
    assert f"UID:visit-{booked['id']}@xtrix" in text
    colour = booked["items"][1]
    assert "DTSTART:" + colour["start"].replace("-", "").replace(":", "") in text
    assert "SUMMARY:Feed Colour" in text
    assert "Feed Cut" not in text
