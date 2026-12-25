"""XT-1197: the plan change stays on the same Stripe subscription without an immediate charge and without moving the
paid period. Stripe moves the billing date and invoices at once when the interval changes (month <-> year), so such
a change is refused before Stripe; a subscription bought with an offer code keeps its plan too. The subscription
tells the page whether it carries an offer, so the page offers only what the api allows."""
import pytest

from app.db.models.subscription_plan import SubscriptionPlan
from tests.test_stripe_billing import billing, stripe_sub  # noqa: F401 - fixture
from tests.test_stripe_plan_change import live  # noqa: F401 - fixture


def _plan(db, plan, yearly):
    query = db.query(SubscriptionPlan).filter(SubscriptionPlan.id != plan.id, SubscriptionPlan.is_active.is_(True),
                                              SubscriptionPlan.is_trial.is_(False), SubscriptionPlan.price > 0,
                                              SubscriptionPlan.currency == plan.currency)
    query = query.filter(SubscriptionPlan.period_days >= 365) if yearly else query.filter(SubscriptionPlan.period_days < 365)
    return query.order_by(SubscriptionPlan.id).first()


def _yearly(db, plan):
    found = _plan(db, plan, yearly=True)
    if found is None:
        found = SubscriptionPlan(code="xt1197_yearly", name="Yearly", period_days=365, price=1000,
                                 currency=plan.currency, is_active=True, is_trial=False)
        db.add(found)
        db.commit()
    return found


def test_month_to_year_is_refused_before_stripe(client, db, billing, live):  # noqa: F811
    sub = stripe_sub(db)
    assert sub.plan.period_days < 365
    before = len(billing["calls"])
    r = client.post(f"/subscriptions/{sub.id}/change-plan", json={"plan_id": _yearly(db, billing["plan"]).id},
                    headers=billing["headers"])
    assert r.status_code == 400, r.text
    assert r.json()["error"]["detail"]["code"] == "plan_interval_change"
    assert len(billing["calls"]) == before and not live
    assert stripe_sub(db).plan_id == billing["plan"].id


def test_an_offer_subscription_is_refused_and_says_so(client, db, billing, live):  # noqa: F811
    sub = stripe_sub(db)
    sub.offer_code = "SPRING"
    db.commit()
    mine = client.get("/subscriptions/me", headers=billing["headers"])
    assert mine.status_code == 200, mine.text
    body = mine.json()
    assert (body[0] if isinstance(body, list) else body)["offer_code"] == "SPRING"
    before = len(billing["calls"])
    r = client.post(f"/subscriptions/{sub.id}/change-plan", json={"plan_id": _plan(db, billing["plan"], yearly=False).id},
                    headers=billing["headers"])
    assert r.status_code == 400, r.text
    assert len(billing["calls"]) == before and not live
