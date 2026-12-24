"""W40: who to call - the visits list filters planned visits by the client's own confirmation.

`confirmed=false` gives the planned visits the client has not confirmed yet (link or Telegram button), `true` the
confirmed ones. Visits that are done, cancelled or no-show are not a call to make, so neither value returns them.
"""
from datetime import timedelta

import pytest

from app.api.core.clock import utcnow
from app.db.models.visit import Visit
from tests.test_client_segments import _client

_hour = [0]


@pytest.fixture
def salon(client, make_user, headers_for):
    owner = make_user("business_owner", full_name="Confirm Owner", email="confirm.owner@example.com")
    headers = headers_for(owner)
    business = client.post("/businesses/", json={"name": "Confirm Salon", "business_type": "salon"}, headers=headers)
    assert business.status_code == 200, business.text
    return {"owner": owner, "headers": headers, "business_id": business.json()["id"]}


def _visit(db, salon, client_id, *, status="planned", confirmed=False):
    _hour[0] += 1
    start = (utcnow() + timedelta(days=2)).replace(minute=0, second=0, microsecond=0) + timedelta(hours=_hour[0])
    visit = Visit(client_id=client_id, specialist_id=salon["owner"].id, business_id=salon["business_id"],
                  date_start=start, date_end=start + timedelta(minutes=30), price=100, status=status,
                  client_confirmed_at=utcnow() if confirmed else None)
    db.add(visit)
    db.commit()
    return visit.id


@pytest.fixture
def book(client, db, salon):
    anna = _client(client, salon, "Quiet Anna")
    bara = _client(client, salon, "Sure Bara")
    return {
        "silent": _visit(db, salon, anna),
        "silent_null_status": _visit(db, salon, anna, status=None),
        "confirmed": _visit(db, salon, bara, confirmed=True),
        "done": _visit(db, salon, anna, status="completed"),
        "cancelled": _visit(db, salon, anna, status="cancelled"),
        "confirmed_done": _visit(db, salon, bara, status="completed", confirmed=True),
    }


def _ids(client, salon, **params):
    response = client.get("/visits/", params={"per_page": 100, **params}, headers=salon["headers"])
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()["items"]}, response.json()["total"]


def test_not_confirmed_gives_only_the_planned_visits_without_the_clients_yes(client, salon, book):
    ids, total = _ids(client, salon, confirmed=False)
    assert ids == {book["silent"], book["silent_null_status"]}
    assert total == 2


def test_confirmed_gives_only_the_planned_visits_the_client_confirmed(client, salon, book):
    ids, total = _ids(client, salon, confirmed=True)
    assert ids == {book["confirmed"]}
    assert total == 1


def test_without_the_filter_every_visit_is_listed(client, salon, book):
    ids, _ = _ids(client, salon)
    assert ids == set(book.values())


def test_another_salon_sees_none_of_them(client, salon, book, make_user, headers_for):
    other_owner = make_user("business_owner", full_name="Other Confirm", email="other.confirm@example.com")
    other = headers_for(other_owner)
    client.post("/businesses/", json={"name": "Other Confirm Salon", "business_type": "salon"}, headers=other)
    response = client.get("/visits/", params={"confirmed": False}, headers=other)
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 0
