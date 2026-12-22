"""Visits per day for the month view of the CRM calendar (W4).

One small answer per month instead of every visit: days are the salon's own days, cancelled visits
don't count, the master filter and the visibility rules are the ones of the visit list.
"""
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from app.db.models.user import User
from tests.test_public_booking_acceptance import _ok, _salon

PRAGUE = ZoneInfo("Europe/Prague")
MONTH = {"date_from": "2030-05-31T22:00:00Z", "date_to": "2030-06-30T22:00:00Z"}


def _at(day: date, hour: int, minute: int = 0) -> str:
    return datetime.combine(day, time(hour, minute), tzinfo=PRAGUE).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _visit(client, salon, person, master, start, **extra):
    return _ok(client.post("/visits/", json={
        "client_id": person["id"], "specialist_id": master, "date_start": start,
        "service_id": salon["service"]["id"], **extra,
    }, headers=salon["headers"]), "visit")


def _counts(response):
    assert response.status_code == 200, response.text
    return {row["day"]: row["count"] for row in response.json()}


def _month(client, salon, person):
    owner, master = salon["owner"].id, salon["employee_id"]
    _visit(client, salon, person, owner, _at(date(2030, 6, 3), 10))
    _visit(client, salon, person, master, _at(date(2030, 6, 3), 10))
    # 00:30 in Prague is still 2 June in UTC: it belongs to the salon's 3 June
    _visit(client, salon, person, owner, _at(date(2030, 6, 3), 0, 30))
    _visit(client, salon, person, owner, _at(date(2030, 6, 4), 12), status="cancelled")
    _visit(client, salon, person, owner, _at(date(2030, 6, 30), 9))
    # 1 July in Prague is outside the June range
    _visit(client, salon, person, owner, _at(date(2030, 7, 1), 9))


def test_counts_visits_by_the_salons_days(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Daycount")
    person = _ok(client.post("/clients/", json={"full_name": "Count Guest"}, headers=salon["headers"]), "client")
    _month(client, salon, person)

    counts = _counts(client.get("/visits/day-counts", params=MONTH, headers=salon["headers"]))
    assert counts == {"2030-06-03": 3, "2030-06-30": 1}

    mine = _counts(client.get("/visits/day-counts", params={**MONTH, "specialist_id": salon["employee_id"]},
                              headers=salon["headers"]))
    assert mine == {"2030-06-03": 1}


def test_a_master_counts_only_their_own_visits(client, make_user, headers_for, db):
    salon = _salon(client, make_user, headers_for, "Daycountstaff")
    person = _ok(client.post("/clients/", json={"full_name": "Count Guest"}, headers=salon["headers"]), "client")
    _month(client, salon, person)
    master = db.query(User).filter(User.id == salon["employee_id"]).one()
    assert _counts(client.get("/visits/day-counts", params=MONTH, headers=headers_for(master))) == {"2030-06-03": 1}


def test_another_salon_sees_no_counts_and_cannot_ask_for_our_master(client, make_user, headers_for):
    ours = _salon(client, make_user, headers_for, "Daycountours")
    person = _ok(client.post("/clients/", json={"full_name": "Count Guest"}, headers=ours["headers"]), "client")
    _month(client, ours, person)
    theirs = _salon(client, make_user, headers_for, "Daycounttheirs")

    assert _counts(client.get("/visits/day-counts", params=MONTH, headers=theirs["headers"])) == {}
    foreign = client.get("/visits/day-counts", params={**MONTH, "specialist_id": ours["employee_id"]},
                         headers=theirs["headers"])
    assert foreign.status_code == 403, foreign.text


def test_refuses_a_missing_reversed_or_too_long_range(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Daycountrange")
    headers = salon["headers"]
    assert client.get("/visits/day-counts", headers=headers).status_code == 422
    reversed_range = {"date_from": MONTH["date_to"], "date_to": MONTH["date_from"]}
    assert client.get("/visits/day-counts", params=reversed_range, headers=headers).status_code == 422
    too_long = {"date_from": "2030-01-01T00:00:00Z", "date_to": "2030-04-01T00:00:00Z"}
    assert client.get("/visits/day-counts", params=too_long, headers=headers).status_code == 422
