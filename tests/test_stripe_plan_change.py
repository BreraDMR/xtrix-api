"""XT-1158: the payer changes the plan of a card subscription inside Stripe instead of writing to support.

The same Stripe subscription gets the new plan's price (the payer's locked price, R23); Stripe settles the
difference on the next invoice (its default proration); the paid period does not move."""
import copy

import pytest
import stripe

from app.api.core.i18n import plan_text
from app.db.models.subscription_plan import SubscriptionPlan
from app.db.models.subscription_price_lock import SubscriptionPriceLock
from tests.test_stripe_billing import billing, stripe_sub  # noqa: F401 - fixture


def _other_plan(db, plan):
    return db.query(SubscriptionPlan).filter(SubscriptionPlan.id != plan.id, SubscriptionPlan.is_active.is_(True),
                                             SubscriptionPlan.is_trial.is_(False), SubscriptionPlan.price > 0,
                                             SubscriptionPlan.currency == plan.currency).order_by(SubscriptionPlan.id).first()


@pytest.fixture
def live(db, billing, monkeypatch):  # noqa: F811
    billing["remote"]["items"]["data"][0].update(id="si_test", price={"id": "price_old", "product": "prod_old"})
    billing["send"]("customer.subscription.created")
    made = []
    monkeypatch.setattr(stripe.Product, "create", lambda **kw: made.append(kw) or {"id": "prod_new"})
    return made


def test_the_plan_changes_on_the_same_stripe_subscription(client, db, billing, live, monkeypatch):  # noqa: F811
    sub = stripe_sub(db)
    end, new = sub.current_period_end, _other_plan(db, billing["plan"])
    seen = {}

    def modify(subscription_id, **kwargs):
        seen.update(kwargs, id=subscription_id)
        remote = copy.deepcopy(billing["remote"])
        remote["metadata"]["plan_id"] = str(new.id)
        return remote

    monkeypatch.setattr(stripe.Subscription, "modify", modify)
    r = client.post(f"/subscriptions/{sub.id}/change-plan", json={"plan_id": new.id}, headers=billing["headers"])
    assert r.status_code == 200, r.text
    assert seen["id"] == "sub_test" and seen["proration_behavior"] == "create_prorations"
    [item] = seen["items"]
    assert item["id"] == "si_test" and item["price_data"]["product"] == "prod_new"
    assert item["price_data"]["currency"] == new.currency.lower()
    assert item["price_data"]["unit_amount"] == int(round(float(new.price) * 100))
    assert seen["metadata"]["plan_id"] == str(new.id) and live[0]["name"] == plan_text(new, "en")[0]
    sub = stripe_sub(db)
    assert sub.plan_id == new.id and sub.current_period_end == end and sub.status == "active"
    assert db.query(SubscriptionPriceLock).filter_by(user_id=billing["owner"].id, plan_id=new.id).count() == 1


@pytest.mark.parametrize("case", ["same_plan", "trial_plan", "pending_cancellation", "missing_plan"])
def test_a_change_that_makes_no_sense_never_reaches_stripe(client, db, billing, live, case):  # noqa: F811
    sub = stripe_sub(db)
    target = _other_plan(db, billing["plan"]).id
    if case == "same_plan":
        target = sub.plan_id
    elif case == "trial_plan":
        target = db.query(SubscriptionPlan).filter(SubscriptionPlan.is_trial.is_(True)).first().id
    elif case == "missing_plan":
        target = 999999
    else:
        sub.status, sub.cancel_at_period_end = "pending_cancellation", True
        db.commit()
    before = len(billing["calls"])
    r = client.post(f"/subscriptions/{sub.id}/change-plan", json={"plan_id": target}, headers=billing["headers"])
    assert r.status_code in (400, 404), r.text
    assert len(billing["calls"]) == before and not live
    assert stripe_sub(db).plan_id == billing["plan"].id


def test_somebody_else_cannot_change_the_plan(client, db, billing, live, make_user, headers_for):  # noqa: F811
    sub = stripe_sub(db)
    other = headers_for(make_user("business_owner", email="plan.thief@example.com"))
    r = client.post(f"/subscriptions/{sub.id}/change-plan", json={"plan_id": _other_plan(db, billing["plan"]).id},
                    headers=other)
    assert r.status_code in (403, 404), r.text
    assert not live and stripe_sub(db).plan_id == billing["plan"].id
