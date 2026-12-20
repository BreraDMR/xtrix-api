"""I6b: a client who brought a friend gets the salon's referral cashback once the friend's first visit is
completed. Decided 08.12 by the default answer: the reward is cashback of the loyalty program (a program with
cashback, a fixed amount in the salon currency), the friend gets an ordinary promo code - nothing special."""
from datetime import timedelta
from decimal import Decimal

import pytest

from app.api.core.clock import utcnow
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.client_cashback_balance import ClientCashbackBalance
from app.db.models.loyalty_program import LoyaltyProgram, LoyaltyTransaction
from tests.tenant_world import build_tenant


def ok(response):
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070071")
    program = db.query(LoyaltyProgram).filter_by(business_id=a["business"]["id"]).one()
    program.program_type, program.cashback_percent = "hybrid", 0
    db.commit()
    ok(client.put("/loyalty/program", json={"referral_cashback": 150}, headers=a["headers"]))
    a["friend"] = ok(client.post("/clients/", json={"full_name": "Alpha Friend", "contact_phone": "+420700719"},
                                 headers=a["headers"]))
    return a


def _visit(client, t, client_id, hours_ago=3):
    start = (utcnow() - timedelta(hours=hours_ago)).replace(minute=0, second=0, microsecond=0)
    return ok(client.post("/visits/", headers=t["headers"], json={
        "client_id": client_id, "specialist_id": t["owner"].id, "service_id": t["service"]["id"],
        "date_start": start.isoformat(), "date_end": (start + timedelta(hours=1)).isoformat(), "price": 500}))


def _complete(client, t, visit):
    return ok(client.put(f"/visits/{visit['id']}", json={"status": "completed", "payment_method": "cash"},
                         headers=t["headers"]))


def _rewards(db, business_id):
    db.expire_all()
    return db.query(LoyaltyTransaction).filter(LoyaltyTransaction.business_id == business_id,
                                               LoyaltyTransaction.referral_client_id.is_not(None)).all()


def test_the_program_keeps_the_referral_reward(client, salon):
    assert ok(client.get("/loyalty/program", headers=salon["headers"]))["referral_cashback"] == 150


def test_who_brought_whom_is_kept_per_salon(client, salon):
    friend, host = salon["friend"]["id"], salon["client"]["id"]
    ok(client.put(f"/loyalty/referrals/{friend}", json={"referred_by_client_id": host}, headers=salon["headers"]))
    seen = ok(client.get(f"/loyalty/referrals/{friend}", headers=salon["headers"]))
    assert seen["referred_by"] == {"id": host, "full_name": "Alpha Klientka"}
    brought = ok(client.get(f"/loyalty/referrals/{host}", headers=salon["headers"]))
    assert brought["friends"] == [{"id": friend, "full_name": "Alpha Friend", "rewarded_at": None}]
    # nobody brings themselves
    assert client.put(f"/loyalty/referrals/{host}", json={"referred_by_client_id": host},
                      headers=salon["headers"]).status_code == 422


def test_the_friends_first_completed_visit_pays_the_host_once(client, db, salon):
    friend, host, bid = salon["friend"]["id"], salon["client"]["id"], salon["business"]["id"]
    ok(client.put(f"/loyalty/referrals/{friend}", json={"referred_by_client_id": host}, headers=salon["headers"]))
    first = _visit(client, salon, friend)
    assert _rewards(db, bid) == []  # booked is not enough
    _complete(client, salon, first)
    [reward] = _rewards(db, bid)
    assert reward.client_id == host and reward.referral_client_id == friend and reward.visit_id is None
    assert reward.transaction_type == "earned" and reward.cashback_amount_exact == Decimal("150.00")
    wallet = db.query(ClientCashbackBalance).filter_by(client_id=host, business_id=bid).one()
    assert wallet.balance == Decimal("150.00") and wallet.currency == reward.cashback_currency
    _complete(client, salon, _visit(client, salon, friend, hours_ago=6))
    assert len(_rewards(db, bid)) == 1
    # once paid, the host can no longer be changed
    other = ok(client.post("/clients/", json={"full_name": "Alpha Other", "contact_phone": "+420700718"},
                           headers=salon["headers"]))
    assert client.put(f"/loyalty/referrals/{friend}", json={"referred_by_client_id": other["id"]},
                      headers=salon["headers"]).status_code == 409
    assert ok(client.get(f"/loyalty/referrals/{host}", headers=salon["headers"]))["friends"][0]["rewarded_at"]


def test_a_friend_who_had_come_before_brings_nothing(client, db, salon):
    friend, host = salon["friend"]["id"], salon["client"]["id"]
    _complete(client, salon, _visit(client, salon, friend, hours_ago=8))
    r = client.put(f"/loyalty/referrals/{friend}", json={"referred_by_client_id": host}, headers=salon["headers"])
    assert r.status_code == 409
    assert _rewards(db, salon["business"]["id"]) == []


def test_no_reward_without_the_setting_or_an_active_program(client, db, salon):
    friend, host, bid = salon["friend"]["id"], salon["client"]["id"], salon["business"]["id"]
    ok(client.put(f"/loyalty/referrals/{friend}", json={"referred_by_client_id": host}, headers=salon["headers"]))
    db.query(LoyaltyProgram).filter_by(business_id=bid).update({"referral_cashback": None})
    db.commit()
    _complete(client, salon, _visit(client, salon, friend))
    assert _rewards(db, bid) == []
    assert db.query(ClientBusinessRelation).filter_by(client_id=friend, business_id=bid).one().referral_rewarded_at is None


def test_a_points_only_program_has_no_referral_cashback(client, db, salon):
    db.query(LoyaltyProgram).filter_by(business_id=salon["business"]["id"]).update({"program_type": "points"})
    db.commit()
    r = client.put("/loyalty/program", json={"referral_cashback": 100}, headers=salon["headers"])
    assert r.status_code == 422


def test_salons_do_not_link_each_others_clients(client, make_user, headers_for, salon):
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070072")
    friend = salon["friend"]["id"]
    assert client.put(f"/loyalty/referrals/{friend}", json={"referred_by_client_id": b["client"]["id"]},
                      headers=salon["headers"]).status_code == 404
    assert client.put(f"/loyalty/referrals/{b['client']['id']}", json={"referred_by_client_id": friend},
                      headers=b["headers"]).status_code == 404
    assert client.get(f"/loyalty/referrals/{friend}", headers=b["headers"]).status_code == 404
