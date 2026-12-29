"""Manual connection of a salon by a platform admin while online payment is off (XT-1232): an approved
offer from the catalogue, its limits and price, until a given day. Only platform admins."""
from datetime import date, timedelta
from decimal import Decimal

from app.api.core.clock import utcnow
from app.db.models.subscription import Subscription
from app.db.models.subscription_plan import SubscriptionPlan
from tests.tenant_world import build_tenant

URL = "/platform/manual-subscriptions"


def _until(days=30):
    return (date.today() + timedelta(days=days)).isoformat()


def _live(db, user_id):
    now = utcnow()
    return [sub for sub in db.query(Subscription).filter(Subscription.user_id == user_id).all()
            if sub.status == "active" and (sub.current_period_end is None or sub.current_period_end > now)]


def test_only_platform_admins_connect_and_list(client, make_user, headers_for):
    owner = make_user("business_owner")
    body = {"owner_email": owner.email, "offer_code": "crm_starter_czk", "period_end": _until()}
    for role in ("business_owner", "specialist", "employee"):
        headers = headers_for(make_user(role))
        assert client.post(URL, json=body, headers=headers).status_code == 403
        assert client.get(URL, headers=headers).status_code == 403
    assert client.post(URL, json=body).status_code == 401
    assert client.get(URL).status_code == 401


def test_a_closed_salon_gets_the_offer_limits_at_once(client, db, make_user, headers_for):
    salon = build_tenant(client, make_user, headers_for, "Manual", "+42071011")
    owner = salon["owner"]
    db.query(Subscription).filter(Subscription.user_id == owner.id).delete()
    db.commit()
    assert client.get("/subscriptions/access", headers=salon["headers"]).json()["crm_mode"] == "blocked"
    admin = headers_for(make_user("admin"))

    r = client.post(URL, json={"owner_email": owner.email.upper(), "offer_code": "crm_standard_czk",
                               "period_end": _until(30)}, headers=admin)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["owner_email"] == owner.email and out["offer_code"] == "crm_standard_czk" and out["product"] == "crm"
    assert out["business_name"] == "Manual Salon"

    assert client.get("/subscriptions/access", headers=salon["headers"]).json()["crm_mode"] == "full"
    usage = client.get("/subscriptions/usage", headers=salon["headers"]).json()
    assert usage["crm"]["limit"] == 300 and usage["crm"]["offer_code"] == "crm_standard_czk"
    sub = db.get(Subscription, out["id"])
    assert sub.provider == "manual" and not sub.is_trial
    plan = db.get(SubscriptionPlan, sub.plan_id)
    # price and currency come from the catalogue, not an old admin plan; nobody can buy this plan row
    assert (Decimal(str(plan.price)), plan.currency.upper(), plan.is_active) == (Decimal(400), "CZK", False)
    # the employee rides on the owner's plan
    staff = client.get("/subscriptions/usage", headers=headers_for(db.get(type(owner), salon["employee_user_id"])))
    assert staff.json()["crm"]["limit"] == 300


def test_ai_is_connected_on_its_own(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    admin = headers_for(make_user("admin"))
    assert client.post(URL, json={"owner_email": owner.email, "offer_code": "crm_starter_czk",
                                  "period_end": _until()}, headers=admin).status_code == 201
    assert client.post(URL, json={"owner_email": owner.email, "offer_code": "ai_pro_czk",
                                  "period_end": _until()}, headers=admin).status_code == 201
    usage = client.get("/subscriptions/usage", headers=headers_for(owner)).json()
    assert usage["crm"]["offer_code"] == "crm_starter_czk" and usage["crm"]["limit"] == 100
    assert usage["ai"]["offer_code"] == "ai_pro_czk" and usage["ai"]["daily_requests_limit"] == 50


def test_the_trial_ends_and_a_second_manual_plan_replaces_the_first(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    admin = headers_for(make_user("admin"))
    trial_plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.is_trial.is_(True)).first()
    db.query(Subscription).filter(Subscription.user_id == owner.id).delete()
    db.add(Subscription(user_id=owner.id, plan_id=trial_plan.id, status="active", is_trial=True, trial_start=utcnow(),
                        trial_end=utcnow() + timedelta(days=5), current_period_end=utcnow() + timedelta(days=5)))
    db.commit()
    first = client.post(URL, json={"owner_email": owner.email, "offer_code": "crm_starter_czk",
                                   "period_end": _until(10)}, headers=admin).json()
    second = client.post(URL, json={"owner_email": owner.email, "offer_code": "crm_business_czk",
                                    "period_end": _until(40)}, headers=admin).json()
    db.expire_all()
    live = _live(db, owner.id)
    assert [sub.id for sub in live] == [second["id"]]
    assert first["id"] != second["id"]
    listed = [row for row in client.get(URL, headers=admin).json() if row["owner_email"] == owner.email]
    assert [(row["id"], row["offer_code"], row["period_end"][:10]) for row in listed] == \
        [(second["id"], "crm_business_czk", (date.today() + timedelta(days=41)).isoformat())]


def test_a_live_card_subscription_is_not_overwritten(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    plan = db.query(SubscriptionPlan).filter(SubscriptionPlan.code == "solo_basic").one()
    db.add(Subscription(user_id=owner.id, plan_id=plan.id, provider="stripe", external_id="sub_live", status="active",
                        offer_code="crm_starter_czk", current_period_end=utcnow() + timedelta(days=20)))
    db.commit()
    r = client.post(URL, json={"owner_email": owner.email, "offer_code": "crm_standard_czk", "period_end": _until()},
                    headers=headers_for(make_user("admin")))
    assert r.status_code == 409 and r.json()["error"]["detail"]["code"] == "paid_subscription_exists"


def test_wrong_owner_offer_or_day_is_refused(client, db, make_user, headers_for):
    salon = build_tenant(client, make_user, headers_for, "Refused", "+42071022")
    admin = headers_for(make_user("admin"))
    staff_email = db.get(type(salon["owner"]), salon["employee_user_id"]).email

    def post(**body):
        return client.post(URL, json={"owner_email": salon["owner"].email, "offer_code": "crm_starter_czk",
                                      "period_end": _until(), **body}, headers=admin)

    assert post(owner_email="nobody@example.com").status_code == 404
    assert post(owner_email=staff_email).status_code == 400
    assert post(offer_code="crm_unknown").status_code == 400
    assert post(period_end=date.today().isoformat()).status_code == 422
    assert post(period_end=(date.today() + timedelta(days=800)).isoformat()).status_code == 422
    assert post(extra="x").status_code == 422
    assert not [sub for sub in _live(db, salon["owner"].id) if sub.provider == "manual"]
