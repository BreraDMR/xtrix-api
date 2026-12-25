"""Platform growth for the platform admins (XT-1154): sign-ups by day, trials turning paid, subscription
revenue per currency and churn over the asked period. Counts and sums only, never client data."""
from datetime import timedelta
from decimal import Decimal

from app.api.core.clock import utcnow
from app.db.models.business import Business
from app.db.models.subscription import Subscription
from app.db.models.subscription_plan import SubscriptionPlan
from app.db.models.transaction import Transaction
from tests.tenant_world import build_tenant


def _plan(db, code, *, trial=False):
    plan = SubscriptionPlan(code=code, name=code, period_days=14 if trial else 30, price=Decimal("0" if trial else "299"),
                            currency="czk", is_trial=trial, trial_days=14 if trial else None)
    db.add(plan)
    db.flush()
    return plan


def _sub(db, user, plan, *, created, trial=False, status="active", cancelled=None, trial_end=None):
    sub = Subscription(user_id=user.id, plan_id=plan.id, status=status, is_trial=trial, created_at=created,
                       trial_start=created if trial else None, trial_end=trial_end, cancelled_at=cancelled,
                       provider=None if trial else "stripe", current_period_end=utcnow() + timedelta(days=20))
    db.add(sub)
    db.flush()
    return sub


def _pay(db, sub, amount, currency, *, days_ago, status="succeeded"):
    db.add(Transaction(subscription_id=sub.id, amount=Decimal(amount), currency=currency, payment_method="card",
                       status=status, transaction_date=utcnow() - timedelta(days=days_ago)))


def test_only_platform_admins_see_the_growth(client, make_user, headers_for):
    for role in ("business_owner", "specialist", "employee"):
        assert client.get("/platform/growth", headers=headers_for(make_user(role))).status_code == 403
    assert client.get("/platform/growth").status_code == 401


def test_sign_ups_trials_revenue_and_churn_for_the_period(client, db, make_user, headers_for):
    alpha = build_tenant(client, make_user, headers_for, "Alpha", "+42070011")
    build_tenant(client, make_user, headers_for, "Bravo", "+42070022")
    old = build_tenant(client, make_user, headers_for, "Old", "+42070033")
    demo = build_tenant(client, make_user, headers_for, "Demo", "+42070044")
    db.query(Business).filter(Business.id == old["business"]["id"]).update({"created_at": utcnow() - timedelta(days=40)})
    db.query(Business).filter(Business.id == demo["business"]["id"]).update({"is_demo": True})
    admin = make_user("admin")
    db.query(Transaction).delete()
    db.query(Subscription).delete()
    now = utcnow()
    trial, paid = _plan(db, "g-trial", trial=True), _plan(db, "g-paid")
    a, b, c, d = (make_user("business_owner") for _ in range(4))
    db.query(Subscription).filter(Subscription.user_id.in_([a.id, b.id, c.id, d.id])).delete()
    # a: trial over 6 days ago, paid since then; b: trial over without paying; c: trial still running
    _sub(db, a, trial, created=now - timedelta(days=20), trial=True, status="expired", trial_end=now - timedelta(days=6))
    a_paid = _sub(db, a, paid, created=now - timedelta(days=6))
    _sub(db, b, trial, created=now - timedelta(days=17), trial=True, status="expired", trial_end=now - timedelta(days=3))
    _sub(db, c, trial, created=now - timedelta(days=9), trial=True, trial_end=now + timedelta(days=5))
    # d: paid for two months, cancelled 10 days ago
    d_paid = _sub(db, d, paid, created=now - timedelta(days=60), status="cancelled", cancelled=now - timedelta(days=10))
    _pay(db, a_paid, "299.00", "czk", days_ago=6)
    _pay(db, a_paid, "100.00", "czk", days_ago=5, status="failed")
    _pay(db, d_paid, "10.00", "eur", days_ago=40)
    db.commit()

    r = client.get("/platform/growth", params={"days": 30}, headers=headers_for(admin))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["days"] == 30
    today = now.date().isoformat()
    assert body["signups_total"] == 2  # Alpha and Bravo; the old salon and the demo are not counted
    assert body["signups"] == [{"day": today, "salons": 2}]
    assert alpha["business"]["id"]
    assert body["trials_started"] == 3
    assert body["trials_ended"] == 2
    assert body["trials_converted"] == 1
    assert body["conversion_rate"] == 0.5
    assert body["new_paying"] == 1
    assert body["active_paying"] == 1
    assert body["churned"] == 1
    assert body["churn_rate"] == 0.5
    assert body["revenue"] == [{"currency": "CZK", "amount": "299.00"}]


def test_an_empty_period_has_no_rates(client, db, make_user, headers_for):
    db.query(Transaction).delete()
    db.query(Subscription).delete()
    db.commit()
    body = client.get("/platform/growth", params={"days": 7}, headers=headers_for(make_user("admin"))).json()
    assert body["conversion_rate"] is None
    assert body["churn_rate"] is None
    assert body["revenue"] == []
