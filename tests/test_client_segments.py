"""D3: ready-made client segments - in the list, the exports and with counts.

Only completed visits count as coming; planned ones in the future are "the next visit". A segment narrows the cards
the user may see anyway, in the user's own salon.
"""
from datetime import date, timedelta

import pytest

from app.api.core import client_segments
from app.api.core.clock import utcnow
from app.db.models.user import User
from app.db.models.visit import Visit


@pytest.fixture
def salon(client, make_user, headers_for):
    owner = make_user("business_owner", full_name="Segment Owner", email="segment.owner@example.com")
    headers = headers_for(owner)
    business = client.post("/businesses/", json={"name": "Segment Salon", "business_type": "salon"}, headers=headers)
    assert business.status_code == 200, business.text
    return {"owner": owner, "headers": headers, "business_id": business.json()["id"]}


def _client(client, salon, name, **extra):
    row = client.post("/clients/", json={"full_name": name, **extra}, headers=salon["headers"])
    assert row.status_code == 200, row.text
    return row.json()["id"]


def _visit(db, salon, client_id, days_ago, status="completed"):
    # a distinct hour per client and visit: one specialist can't hold two visits at once
    start = (utcnow() - timedelta(days=days_ago)).replace(minute=0, second=0, microsecond=0) \
        + timedelta(minutes=client_id % 50)
    db.add(Visit(client_id=client_id, specialist_id=salon["owner"].id, business_id=salon["business_id"],
                 date_start=start, date_end=start + timedelta(minutes=30), price=10, status=status))
    db.commit()


def _ids(client, salon, segment, headers=None):
    response = client.get("/clients/", params={"segment": segment, "per_page": 100}, headers=headers or salon["headers"])
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()["items"]}


@pytest.fixture
def people(client, db, salon):
    p = {}
    p["new"] = _client(client, salon, "New Nina")
    _visit(db, salon, p["new"], 5)
    p["regular"] = _client(client, salon, "Regular Rita")          # every ~30 days, last 20 days ago
    for days in (110, 80, 50, 20):
        _visit(db, salon, p["regular"], days)
    p["sleeping"] = _client(client, salon, "Sleeping Sara")         # every ~14 days, last 30 days ago (> 21)
    for days in (72, 58, 44, 30):
        _visit(db, salon, p["sleeping"], days)
    p["lost"] = _client(client, salon, "Lost Lara")
    _visit(db, salon, p["lost"], 200)
    _visit(db, salon, p["lost"], 90)
    p["booked"] = _client(client, salon, "Booked Bara")             # came, and has the next one planned
    _visit(db, salon, p["booked"], 40)
    _visit(db, salon, p["booked"], -3, status="planned")
    p["noshow"] = _client(client, salon, "Noshow Nora")
    _visit(db, salon, p["noshow"], 10, status="no_show")
    birthday = date.today() + timedelta(days=3)
    p["birthday"] = _client(client, salon, "Birthday Bea", birth_date=birthday.replace(year=1990).isoformat())
    p["vip"] = _client(client, salon, "Vip Vera")
    client.put(f"/clients/{p['vip']}/profile", json={"tags": ["VIP"]}, headers=salon["headers"])
    p["never"] = _client(client, salon, "Never Nela")                # card only, no visits
    return p


def test_each_ready_segment_picks_its_clients(client, salon, people):
    p = people
    assert _ids(client, salon, "new") == {p["new"]}
    assert _ids(client, salon, "returning") == {p["regular"], p["sleeping"]}
    assert _ids(client, salon, "lost") == {p["lost"]}
    assert _ids(client, salon, "sleeping") == {p["sleeping"]}
    assert _ids(client, salon, "no_next_visit") == {p["new"], p["regular"], p["sleeping"], p["lost"]}
    assert _ids(client, salon, "birthday_week") == {p["birthday"]}
    assert _ids(client, salon, "vip") == {p["vip"]}
    assert _ids(client, salon, "no_show") == {p["noshow"]}


def test_segment_counts_match_the_list(client, salon, people):
    response = client.get("/businesses/me/client-segments/builtin", headers=salon["headers"])
    assert response.status_code == 200, response.text
    counts = {item["key"]: item["clients"] for item in response.json()}
    assert set(counts) == set(client_segments.SEGMENTS)
    for key, count in counts.items():
        assert count == len(_ids(client, salon, key)), key


def test_segment_goes_into_the_export(client, salon, people):
    exported = client.get("/clients/export/csv", params={"segment": "lost"}, headers=salon["headers"])
    assert exported.status_code == 200, exported.text
    assert "Lost Lara" in exported.text and "Regular Rita" not in exported.text
    assert client.get("/clients/", params={"segment": "everyone"}, headers=salon["headers"]).status_code == 422


def test_rhythm_needs_a_habit_and_uses_the_usual_gap():
    now = utcnow()
    visits = [now - timedelta(days=d) for d in (72, 58, 44, 30)]
    assert client_segments.is_sleeping(visits, now, planned_ahead=False)
    assert not client_segments.is_sleeping(visits, now, planned_ahead=True)
    # 30 days since the last against a usual 14: asleep; 20 days against 30: not
    assert not client_segments.is_sleeping([now - timedelta(days=d) for d in (110, 80, 50, 20)], now, planned_ahead=False)
    # two visits are not a habit yet
    assert not client_segments.is_sleeping([now - timedelta(days=d) for d in (100, 90)], now, planned_ahead=False)


def test_birthday_week_wraps_the_year_and_leap_days():
    assert client_segments.birthday_within(date(1990, 1, 2), date(2026, 12, 29), 7)
    assert not client_segments.birthday_within(date(1990, 1, 9), date(2026, 12, 29), 7)
    # 29 February counts on 28 February in a common year
    assert client_segments.birthday_within(date(1992, 2, 29), date(2027, 2, 25), 7)


def test_another_salon_and_assigned_staff_see_only_their_clients(client, db, make_user, headers_for, salon, people):
    other_owner = make_user("business_owner", full_name="Other Owner", email="segment.other@example.com")
    other = headers_for(other_owner)
    client.post("/businesses/", json={"name": "Other Segment Salon", "business_type": "salon"}, headers=other)
    assert _ids(client, salon, "lost", headers=other) == set()
    counts = {item["key"]: item["clients"] for item in
              client.get("/businesses/me/client-segments/builtin", headers=other).json()}
    assert all(count == 0 for count in counts.values())

    employee = client.post("/employees/create-with-user", json={"full_name": "Seg Staff", "email": "seg.staff@example.com"},
                           headers=salon["headers"]).json()
    client.put(f"/employees/{employee['id']}", json={"permissions": {"assigned_client_ids": [people["regular"]]}},
               headers=salon["headers"])
    staff = headers_for(db.get(User, employee["employee_user_id"]))
    assert _ids(client, salon, "returning", headers=staff) == {people["regular"]}
    staff_counts = {item["key"]: item["clients"] for item in
                    client.get("/businesses/me/client-segments/builtin", headers=staff).json()}
    assert staff_counts["returning"] == 1 and staff_counts["lost"] == 0
