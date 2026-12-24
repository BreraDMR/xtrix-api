"""W42: the client list shows when each client last came and how many times, and sorts by it.

Coming means a completed visit in this salon, as in the segments (D3): planned, cancelled, no-show and deleted visits
don't count, and nor do visits in another salon.
"""
import csv
import io
from datetime import timedelta

import pytest

from app.api.core.clock import utcnow
from app.db.models.visit import Visit
from tests.test_client_segments import _client, salon  # noqa: F401 - the shared fixture

_hour = [0]


def _visit(db, business_id, specialist_id, client_id, days, status="completed", deleted=False):
    _hour[0] += 1
    start = (utcnow() + timedelta(days=days)).replace(minute=0, second=0, microsecond=0) + timedelta(hours=_hour[0] % 12)
    visit = Visit(client_id=client_id, specialist_id=specialist_id, business_id=business_id, date_start=start,
                  date_end=start + timedelta(minutes=30), price=10, status=status,
                  deleted_at=utcnow() if deleted else None)
    db.add(visit)
    db.commit()
    return visit


@pytest.fixture
def book(client, db, salon):  # noqa: F811
    bid, owner = salon["business_id"], salon["owner"].id
    regular = _client(client, salon, "Regular Rita")
    once = _client(client, salon, "Once Olga")
    never = _client(client, salon, "Never Nina")
    last = _visit(db, bid, owner, regular, -3)
    _visit(db, bid, owner, regular, -40)
    _visit(db, bid, owner, regular, -80)
    _visit(db, bid, owner, regular, 5, status="planned")
    _visit(db, bid, owner, regular, -1, status="cancelled")
    _visit(db, bid, owner, regular, -2, deleted=True)
    _visit(db, bid, owner, once, -100)
    _visit(db, bid, owner, never, -10, status="no_show")
    return {"regular": regular, "once": once, "never": never, "last": last}


def _items(client, salon, **params):  # noqa: F811
    response = client.get("/clients/", params={"per_page": 100, **params}, headers=salon["headers"])
    assert response.status_code == 200, response.text
    return response.json()["items"]


def test_each_row_says_when_the_client_last_came_and_how_often(client, salon, book):  # noqa: F811
    rows = {row["id"]: row for row in _items(client, salon)}
    assert rows[book["regular"]]["visits_count"] == 3
    assert rows[book["regular"]]["last_visit_at"].startswith(book["last"].date_start.isoformat()[:16])
    assert rows[book["once"]]["visits_count"] == 1
    assert rows[book["never"]]["visits_count"] == 0
    assert rows[book["never"]]["last_visit_at"] is None


def test_the_list_sorts_by_the_last_visit_and_the_count(client, salon, book):  # noqa: F811
    by_last = [row["id"] for row in _items(client, salon, sort_by="last_visit_at", sort_order="desc")]
    # never came - last either way
    assert by_last == [book["regular"], book["once"], book["never"]]
    assert [row["id"] for row in _items(client, salon, sort_by="last_visit_at")] == \
        [book["once"], book["regular"], book["never"]]
    by_count = [row["id"] for row in _items(client, salon, sort_by="visits_count", sort_order="desc")]
    assert by_count == [book["regular"], book["once"], book["never"]]


def test_visits_in_another_salon_do_not_count(client, db, salon, book, make_user, headers_for):  # noqa: F811
    other_owner = make_user("business_owner", full_name="Other Visits", email="other.visits@example.com")
    other = client.post("/businesses/", json={"name": "Other Visits Salon", "business_type": "salon"},
                        headers=headers_for(other_owner)).json()
    _visit(db, other["id"], other_owner.id, book["once"], -1)
    rows = {row["id"]: row for row in _items(client, salon)}
    assert rows[book["once"]]["visits_count"] == 1


def test_the_export_sorts_the_same_way(client, salon, book):  # noqa: F811
    response = client.get("/clients/export/csv", params={"sort_by": "visits_count", "sort_order": "desc"},
                          headers=salon["headers"])
    assert response.status_code == 200, response.text
    ids = [int(row["ID"]) for row in csv.DictReader(io.StringIO(response.text.lstrip("﻿")))]
    assert ids == [book["regular"], book["once"], book["never"]]
