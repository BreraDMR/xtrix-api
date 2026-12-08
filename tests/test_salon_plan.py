"""I5b: the salon's plan for a month - revenue in the salon currency and the number of visits - against the fact.

Fact = completed visits of that month (in the salon's time zone) in the plan currency, plus product sales in it;
visits in other currencies are never converted, only counted as left out.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.db.models.visit import Visit


def _ok(r, codes=(200, 201)):
    assert r.status_code in codes, r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Plan Salon", "business_type": "salon", "currency": "CZK",
                                                     "timezone": "Europe/Prague"}, headers=h))
    person = _ok(client.post("/clients/", json={"full_name": "Plan Client"}, headers=h))
    return {"owner": owner, "h": h, "business": business, "client": person}


def _this_month():
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m"), now


def _visit(db, salon, when, price, currency="CZK", status="completed"):
    db.add(Visit(client_id=salon["client"]["id"], specialist_id=salon["owner"].id, business_id=salon["business"]["id"],
                 date_start=when, date_end=when + timedelta(minutes=30), status=status, price=price,
                 currency_snapshot=currency))
    db.commit()


def test_a_plan_against_the_fact(client, db, salon):
    month, now = _this_month()
    saved = client.put(f"/analytics/plan/{month}", json={"revenue_target": "10000", "visits_target": 20},
                       headers=salon["h"])
    assert saved.status_code == 200, saved.text
    start = now.replace(day=1, hour=9, minute=0, second=0, microsecond=0, tzinfo=None)
    _visit(db, salon, start, 1500)
    _visit(db, salon, start + timedelta(hours=1), 500)
    _visit(db, salon, start + timedelta(hours=2), 700, status="planned")      # not came yet
    _visit(db, salon, start + timedelta(hours=3), 40, currency="EUR")        # never converted
    _visit(db, salon, start - timedelta(days=3), 999)                         # last month
    product = _ok(client.post("/products/", json={"business_id": salon["business"]["id"], "name": "Oil",
                                                  "quantity": 5, "price_per_unit": 250}, headers=salon["h"]))
    _ok(client.post("/stock/sales", json={"product_id": product["id"], "quantity": 2, "payment_method": "cash"},
                    headers=salon["h"]))
    body = _ok(client.get("/analytics/plan", params={"month": month}, headers=salon["h"]))
    assert body["currency"] == "CZK"
    assert Decimal(body["revenue_target"]) == Decimal("10000") and body["visits_target"] == 20
    assert Decimal(body["revenue_fact"]) == Decimal("2500")          # 1500 + 500 + sales 500
    assert body["visits_fact"] == 3                                   # completed visits, any currency
    assert body["other_currency_visits"] == 1


def test_a_month_without_a_plan_still_shows_the_fact(client, db, salon):
    month, _ = _this_month()
    body = _ok(client.get("/analytics/plan", params={"month": month}, headers=salon["h"]))
    assert body["revenue_target"] is None and body["visits_target"] is None
    assert Decimal(body["revenue_fact"]) == 0 and body["visits_fact"] == 0


def test_bad_months_and_targets(client, salon):
    assert client.put("/analytics/plan/2026-13", json={"visits_target": 1}, headers=salon["h"]).status_code == 422
    assert client.put("/analytics/plan/2026-01", json={"revenue_target": "-1"}, headers=salon["h"]).status_code == 422
    assert client.get("/analytics/plan", params={"month": "May"}, headers=salon["h"]).status_code == 422


def test_only_the_owner_sets_the_plan_and_only_this_salon_sees_it(client, db, make_user, headers_for, salon):
    month, _ = _this_month()
    _ok(client.put(f"/analytics/plan/{month}", json={"visits_target": 5}, headers=salon["h"]))
    _ok(client.post("/employees/create-with-user", json={"full_name": "Staff", "email": "staff.plan@example.com"},
                    headers=salon["h"]))
    from app.db.models.user import User
    staff = db.query(User).filter(User.email == "staff.plan@example.com").one()
    assert client.put(f"/analytics/plan/{month}", json={"visits_target": 50}, headers=headers_for(staff)).status_code == 403
    other = make_user("business_owner")
    oh = headers_for(other)
    _ok(client.post("/businesses/", json={"name": "Other", "business_type": "salon", "currency": "CZK"}, headers=oh))
    assert _ok(client.get("/analytics/plan", params={"month": month}, headers=oh))["visits_target"] is None
