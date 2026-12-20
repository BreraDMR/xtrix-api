"""H4 "four hands": two items of one visit at the same time, each with its own master.

An item marked ``parallel`` starts together with the item before it; the next ordinary item
starts once the longest item of that group ends. One master can't do two items at once.
"""
from datetime import datetime, timedelta

from app.db.models.visit import Visit
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok
from tests.test_public_booking_chain_masters import _chain, _slot, _with_colour


def _at(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).replace(tzinfo=None)


def _iso(moment):
    return moment.isoformat() + "Z"


def _crm_visit(client, salon, start, items):
    guest = salon.get("client") or _ok(client.post("/clients/", json={
        "full_name": "Four Hands Client", "contact_phone": "+420700555919",
    }, headers=salon["headers"]), "client")
    salon["client"] = guest
    return client.post("/visits/", headers=salon["headers"], json={
        "client_id": guest["id"], "specialist_id": salon["owner"].id,
        "service_id": items[0]["service_id"], "date_start": start, "items": items,
    })


def test_a_crm_visit_runs_two_items_at_once(client, make_user, headers_for):
    salon = _with_colour(client, make_user, headers_for, "Fours")
    owner, employee = salon["owner"].id, salon["employee_id"]
    noon, _day = _local_utc(hour=12)
    visit = _ok(_crm_visit(client, salon, noon, [
        {"service_id": salon["service"]["id"], "specialist_id": owner},
        {"service_id": salon["colour"]["id"], "specialist_id": employee, "parallel": True},
    ]), "four hands")
    cut, colour = visit["items"]
    assert colour["parallel"] is True and cut["parallel"] is False
    assert _at(colour["date_start"]) == _at(cut["date_start"]) == _at(noon)
    assert _at(colour["date_end"]) == _at(noon) + timedelta(minutes=30)
    # the visit lasts as long as its longest item, not the sum
    assert _at(visit["date_end"]) == _at(noon) + timedelta(minutes=60)


def test_the_next_item_waits_for_the_longest_of_the_group(client, make_user, headers_for):
    salon = _with_colour(client, make_user, headers_for, "Group")
    owner, employee = salon["owner"].id, salon["employee_id"]
    ten, _day = _local_utc(hour=10)
    visit = _ok(_crm_visit(client, salon, ten, [
        {"service_id": salon["colour"]["id"], "specialist_id": employee},
        {"service_id": salon["service"]["id"], "specialist_id": owner, "parallel": True},
        {"service_id": salon["colour"]["id"], "specialist_id": employee},
    ]), "group")
    third = visit["items"][2]
    assert _at(third["date_start"]) == _at(ten) + timedelta(minutes=60)
    assert _at(visit["date_end"]) == _at(ten) + timedelta(minutes=90)


def test_one_master_cannot_do_two_items_at_once(client, make_user, headers_for):
    salon = _with_colour(client, make_user, headers_for, "Twice")
    employee = salon["employee_id"]
    noon, _day = _local_utc(hour=12)
    same = _crm_visit(client, salon, noon, [
        {"service_id": salon["service"]["id"], "specialist_id": employee},
        {"service_id": salon["colour"]["id"], "specialist_id": employee, "parallel": True},
    ])
    assert same.status_code == 422, same.text
    assert same.json()["error"]["detail"]["code"] == "parallel_same_master"
    first = _crm_visit(client, salon, noon, [
        {"service_id": salon["colour"]["id"], "specialist_id": employee, "parallel": True},
    ])
    assert first.status_code == 422, first.text
    assert first.json()["error"]["detail"]["code"] == "parallel_first_item"


def test_a_parallel_item_is_checked_against_its_own_master(client, make_user, headers_for):
    salon = _with_colour(client, make_user, headers_for, "Clash")
    owner, employee = salon["owner"].id, salon["employee_id"]
    noon, _day = _local_utc(hour=12)
    _ok(_book(client, salon, _body(salon, noon, "clash-busy-1", staff_id=employee, email="b@example.com")), "busy")
    clash = _crm_visit(client, salon, noon, [
        {"service_id": salon["service"]["id"], "specialist_id": owner},
        {"service_id": salon["colour"]["id"], "specialist_id": employee, "parallel": True},
    ])
    assert clash.status_code == 409, clash.text


def test_online_four_hands_books_and_frees_both_masters(client, make_user, headers_for, db):
    salon = _with_colour(client, make_user, headers_for, "Online")
    owner, employee = salon["owner"].id, salon["employee_id"]
    noon, day = _local_utc(hour=12)
    params = {
        "service_ids": [salon["service"]["id"], salon["colour"]["id"]],
        "staff_ids": [owner, employee], "parallel": ["false", "true"], "date_from": day.isoformat(),
    }
    slots = _ok(client.get(f"/public/booking/{salon['slug']}/chain-slots", params=params), "slots")
    assert _slot(slots, noon)["staff_ids"] == [owner, employee]
    booked = _ok(_book(client, salon, _chain(salon, noon, "online-four-1", [owner, employee],
                                             parallel=[False, True])), "four hands online")
    cut, colour = booked["items"]
    assert cut["start"] == colour["start"] == noon
    assert booked["end"] == _iso(_at(noon) + timedelta(minutes=60))
    slots = _ok(client.get(f"/public/booking/{salon['slug']}/chain-slots", params=params), "slots after")
    assert _slot(slots, noon) is None

    from app.api.core.booking_manage_access import issue_token
    raw, _ = issue_token(db, db.get(Visit, booked["id"]))
    target = _at(noon) - timedelta(hours=2)
    moved = _ok(client.post("/public/booking-management/reschedule", headers={"X-Booking-Token": raw},
                            json={"start": _iso(target)}), "move")
    assert moved["end"] == _iso(target + timedelta(minutes=60))
    db.expire_all()
    items = sorted(db.get(Visit, booked["id"]).items, key=lambda item: item.position)
    assert [item.date_start for item in items] == [target, target]
    assert items[1].parallel is True


def test_online_parallel_needs_a_master_per_item(client, make_user, headers_for):
    salon = _with_colour(client, make_user, headers_for, "Shape")
    noon, _day = _local_utc(hour=12)
    body = _chain(salon, noon, "shape-par-1", [salon["owner"].id, salon["employee_id"]], parallel=[True, False])
    assert _book(client, salon, body).status_code == 422
    body = _chain(salon, noon, "shape-par-2", [salon["owner"].id, salon["employee_id"]], parallel=[False])
    assert _book(client, salon, body).status_code == 422
    body = _chain(salon, noon, "shape-par-3", [salon["owner"].id, salon["employee_id"]], parallel=[False, True])
    body.pop("staff_ids")
    body["staff_id"] = salon["owner"].id
    assert _book(client, salon, body).status_code == 422
