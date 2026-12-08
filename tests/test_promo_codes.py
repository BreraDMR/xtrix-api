"""I6a: salon promo codes - a discount at payment, booked like a loyalty payment, under the same cap.

Decided 08.12 by the default answer: a code is a `spent` loyalty row carrying only the discount, so the
settlement, the price after loyalty and the salary base read it like bonuses. One code per visit; the
code and the bonuses together stay under the program's "pay with bonuses up to N %". No active loyalty
program - no codes.
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.api.core.visit_settlement_guard import settlement_reason
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.loyalty_program import LoyaltyProgram, LoyaltyTransaction
from tests.tenant_world import build_tenant


def ok(response):
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture
def ab(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070051")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070052")
    return a, b


def _create(client, t, **body):
    return client.post("/loyalty/promo-codes", json={"code": "SPRING10", "percent": "10", **body}, headers=t["headers"])


def _apply(client, t, code="SPRING10", visit=None, client_id=None):
    return client.post("/loyalty/promo-codes/apply", headers=t["headers"], json={
        "code": code, "visit_id": visit or t["visit"]["id"], "client_id": client_id or t["client"]["id"]})


def _second_visit(client, t, days=5):
    start = (date.today() + timedelta(days=days)).isoformat() + "T10:00:00"
    return ok(client.post("/visits/", json={"client_id": t["client"]["id"], "specialist_id": t["owner"].id,
                                             "service_id": t["service"]["id"], "date_start": start, "price": 500},
                          headers=t["headers"]))


def test_the_owner_makes_a_code_and_it_is_one_per_salon_whatever_the_case(client, ab):
    a, b = ab
    made = ok(_create(client, a))
    assert made["code"] == "SPRING10" and made["percent"] == "10.00" and made["amount"] is None
    assert made["is_active"] is True and made["uses"] == 0 and made["once_per_client"] is True
    assert _create(client, a, code="spring10").status_code == 409
    # another salon may have the same word
    assert _create(client, b).status_code in (200, 201)
    # exactly one of percent and amount
    assert _create(client, a, code="BOTH", amount="50").status_code == 422
    assert client.post("/loyalty/promo-codes", json={"code": "NONE"}, headers=a["headers"]).status_code == 422
    assert _create(client, a, code="HUGE", percent="101").status_code == 422
    listed = ok(client.get("/loyalty/promo-codes", headers=a["headers"]))
    assert [c["code"] for c in listed] == ["SPRING10"]


def test_staff_apply_codes_but_do_not_make_them(client, db, ab, headers_for):
    from app.db.models.user import User
    a, _ = ab
    staff = headers_for(db.get(User, a["employee_user_id"]))
    assert client.post("/loyalty/promo-codes", json={"code": "X1", "percent": "5"}, headers=staff).status_code == 403


def test_a_code_takes_its_discount_off_the_visit_as_a_loyalty_row(client, db, ab):
    a, _ = ab
    code = ok(_create(client, a))
    applied = ok(_apply(client, a, code="spring10"))
    assert applied["discount_amount"] == "50.00" and applied["currency"] == "EUR"
    row = db.query(LoyaltyTransaction).filter_by(visit_id=a["visit"]["id"], transaction_type="spent").one()
    assert row.points_amount == 0 and not row.cashback_amount and row.promo_code_id == code["id"]
    assert row.discount_amount_exact == Decimal("50.00") and row.discount_currency == "EUR"
    # one code per visit
    assert _apply(client, a).status_code == 409
    assert ok(client.get("/loyalty/promo-codes", headers=a["headers"]))[0]["uses"] == 1
    # the price now has money on it: changing it goes through the settlement correction, as with bonuses
    assert settlement_reason(db, a["visit"]["id"], a["business"]["id"]) == "visit_price_settlement_required"


def test_the_code_and_the_bonuses_share_one_cap(client, db, ab):
    a, _ = ab
    program = db.query(LoyaltyProgram).filter_by(business_id=a["business"]["id"]).one()
    program.max_bonus_payment_percent = 20
    program.currency_per_point = 1
    db.query(ClientBusinessRelation).filter_by(client_id=a["client"]["id"], business_id=a["business"]["id"]
                                               ).update({"loyalty_points": 300})
    db.commit()
    ok(_create(client, a, code="FLAT80", percent=None, amount="80"))
    assert ok(_apply(client, a, code="FLAT80"))["discount_amount"] == "80.00"
    paid = ok(client.post(f"/loyalty/use-points?client_id={a['client']['id']}", headers=a["headers"],
                          json={"visit_id": a["visit"]["id"], "points_to_use": 300}))
    assert paid["discount_amount"] == 20  # 20 % of 500 is 100, the code took 80


def test_a_code_after_bonuses_gets_only_what_is_left_under_the_cap(client, db, ab):
    a, _ = ab
    program = db.query(LoyaltyProgram).filter_by(business_id=a["business"]["id"]).one()
    program.max_bonus_payment_percent = 20
    program.currency_per_point = 1
    db.query(ClientBusinessRelation).filter_by(client_id=a["client"]["id"], business_id=a["business"]["id"]
                                               ).update({"loyalty_points": 90})
    db.commit()
    ok(client.post(f"/loyalty/use-points?client_id={a['client']['id']}", headers=a["headers"],
                   json={"visit_id": a["visit"]["id"], "points_to_use": 90}))
    ok(_create(client, a))
    assert ok(_apply(client, a))["discount_amount"] == "10.00"
    # nothing left: the next visit's cap is its own, this one is full
    ok(_create(client, a, code="MORE", percent="5", once_per_client=False))
    assert _apply(client, a, code="MORE").status_code == 409


@pytest.mark.parametrize("change", [
    {"is_active": False},
    {"ends_on": (date.today() - timedelta(days=1)).isoformat()},
])
def test_a_switched_off_or_ended_code_is_refused(client, ab, change):
    a, _ = ab
    code = ok(_create(client, a))
    ok(client.patch(f"/loyalty/promo-codes/{code['id']}", json=change, headers=a["headers"]))
    r = _apply(client, a)
    assert r.status_code == 400 and r.json()["error"]["message"]


def test_a_code_not_started_yet_is_refused(client, ab):
    a, _ = ab
    ok(_create(client, a, starts_on=(date.today() + timedelta(days=1)).isoformat()))
    assert _apply(client, a).status_code == 400


def test_limits_per_code_and_per_client(client, ab):
    a, _ = ab
    ok(_create(client, a))
    ok(_apply(client, a))
    second = _second_visit(client, a)
    # once per client by default
    assert _apply(client, a, visit=second["id"]).status_code == 409
    code = ok(_create(client, a, code="TWICE", once_per_client=False, max_uses=1))
    ok(_apply(client, a, code="TWICE", visit=second["id"]))
    third = _second_visit(client, a, days=6)
    assert _apply(client, a, code="TWICE", visit=third["id"]).status_code == 409
    assert ok(client.get("/loyalty/promo-codes", headers=a["headers"]))[-1]["uses"] == 1 == code["max_uses"]


def test_no_active_loyalty_program_no_codes(client, db, ab):
    a, _ = ab
    ok(_create(client, a))
    db.query(LoyaltyProgram).filter_by(business_id=a["business"]["id"]).update({"is_active": False})
    db.commit()
    assert _apply(client, a).status_code == 400
    assert db.query(LoyaltyTransaction).filter_by(transaction_type="spent").count() == 0


def test_salons_do_not_reach_each_others_codes_or_visits(client, db, ab):
    a, b = ab
    code = ok(_create(client, a, code="ALPHAONLY"))
    assert _apply(client, b, code="ALPHAONLY").status_code == 400
    assert _apply(client, b, visit=a["visit"]["id"], client_id=a["client"]["id"]).status_code in (403, 404)
    assert client.patch(f"/loyalty/promo-codes/{code['id']}", json={"is_active": False},
                        headers=b["headers"]).status_code == 404
    assert "ALPHAONLY" not in client.get("/loyalty/promo-codes", headers=b["headers"]).text
