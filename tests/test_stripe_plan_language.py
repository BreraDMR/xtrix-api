"""XT-1201: the salon reads its plan on the Stripe payment page and invoice in its own language.

Checkout makes its product inline (price_data.product_data) for every session, so the name and description
follow the payer's language; the page itself gets Stripe's `locale`. A plan change names its new product the
same way. A plan without a translation keeps its stored name."""
import copy

import stripe

from app.api.core.i18n import plan_text
from app.db.models.subscription_plan import SubscriptionPlan
from tests.test_stripe_billing import billing, stripe_sub  # noqa: F401 - fixture
from tests.test_stripe_checkout import checkout  # noqa: F401 - fixture
from tests.test_stripe_plan_change import _other_plan, live  # noqa: F401 - fixture


def test_checkout_names_the_plan_in_the_payers_language(client, checkout, headers_for):  # noqa: F811
    headers = {**headers_for(checkout["user"]), "Accept-Language": "cs-CZ,cs;q=0.9"}
    r = client.post(f"/subscriptions/checkout/create-session?plan_id={checkout['plans'][0].id}", headers=headers)
    assert r.status_code == 200, r.text
    [created] = checkout["remote"]["creates"]
    product = created["line_items"][0]["price_data"]["product_data"]
    assert product == {"name": "Firma: až 3 zaměstnanci", "description": "Až 3 zaměstnanci, všechny funkce"}
    assert created["locale"] == "cs"


def test_checkout_without_a_language_is_english(checkout):  # noqa: F811
    assert checkout["post"]().status_code == 200
    [created] = checkout["remote"]["creates"]
    assert created["line_items"][0]["price_data"]["product_data"]["name"] == "Business: up to 3 employees"
    assert created["locale"] == "en"


def test_a_plan_change_names_the_new_product_in_the_payers_language(client, db, billing, live, monkeypatch):  # noqa: F811
    sub = stripe_sub(db)
    new = _other_plan(db, billing["plan"])
    monkeypatch.setattr(stripe.Subscription, "modify", lambda subscription_id, **kw: copy.deepcopy(
        {**billing["remote"], "metadata": {**billing["remote"]["metadata"], "plan_id": str(new.id)}}))
    r = client.post(f"/subscriptions/{sub.id}/change-plan", json={"plan_id": new.id},
                    headers={**billing["headers"], "Accept-Language": "de"})
    assert r.status_code == 200, r.text
    assert live[0]["name"] == plan_text(new, "de")[0] != new.name


def test_a_plan_without_a_translation_keeps_its_stored_name():
    plan = SubscriptionPlan(code="custom_partner", name="Partner deal", features="Partner terms")
    assert plan_text(plan, "ru") == ("Partner deal", "Partner terms")
    assert plan_text(SubscriptionPlan(code="solo_pro", name="Solo Pro", features="x"), "ru") == (
        "Solo Pro", "Всё из Basic + напоминания, отчёты, маркетинг")
