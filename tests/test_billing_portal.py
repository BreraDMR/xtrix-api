"""The payer changes or removes the card in Stripe's customer portal, without deleting the account."""
import copy

import pytest
import stripe

from app.api.core.config import settings
from app.db.models.stripe_checkout import StripeCheckoutState
from tests.tenant_world import build_tenant


def sdk(data):
    return stripe.StripeObject.construct_from(copy.deepcopy(data), "sk_test_mock")


@pytest.fixture
def portal(monkeypatch):
    monkeypatch.setattr(settings, "stripe_api_key", "sk_test_mock")
    monkeypatch.setattr(settings, "pilot_mode_enabled", False, raising=False)
    calls = []

    def create(**params):
        calls.append(params)
        return sdk({"id": "bps_1", "url": "https://billing.stripe.test/session/bps_1"})

    monkeypatch.setattr(stripe.billing_portal.Session, "create", create)
    return calls


def test_payer_gets_a_portal_link_for_their_own_stripe_customer(client, db, make_user, headers_for, portal):
    owner = make_user("business_owner")
    db.add(StripeCheckoutState(user_id=owner.id, customer_id="cus_owner"))
    db.commit()

    response = client.post("/subscriptions/billing-portal", headers=headers_for(owner))
    assert response.status_code == 200, response.text
    assert response.json() == {"url": "https://billing.stripe.test/session/bps_1"}
    assert portal == [{"customer": "cus_owner", "return_url": f"{settings.frontend_url}/subscription"}]


def test_no_card_yet_is_a_plain_not_found(client, make_user, headers_for, portal):
    owner = make_user("business_owner")
    response = client.post("/subscriptions/billing-portal", headers=headers_for(owner))
    assert response.status_code == 404, response.text
    assert response.json()["error"]["detail"]["code"] == "no_billing_customer"
    assert portal == []


def test_staff_never_open_the_payers_portal(client, db, make_user, headers_for, portal):
    from app.db.models.user import User
    tenant = build_tenant(client, make_user, headers_for, "Portal", "+42071401")
    db.add(StripeCheckoutState(user_id=tenant["owner"].id, customer_id="cus_portal_owner"))
    db.commit()
    staff = db.get(User, tenant["employee_user_id"])
    assert client.post("/subscriptions/billing-portal", headers=headers_for(staff)).status_code == 403
    assert portal == []


def test_pilot_missing_key_and_unconfigured_portal_say_unavailable(client, db, make_user, headers_for, portal, monkeypatch):
    owner = make_user("business_owner")
    db.add(StripeCheckoutState(user_id=owner.id, customer_id="cus_unavailable"))
    db.commit()
    headers = headers_for(owner)

    def not_configured(**params):
        raise stripe.InvalidRequestError("No configuration provided and your test mode default configuration has not been created.", None)

    monkeypatch.setattr(stripe.billing_portal.Session, "create", not_configured)
    response = client.post("/subscriptions/billing-portal", headers=headers)
    assert response.status_code == 503, response.text
    assert response.json()["error"]["detail"]["code"] == "billing_portal_unavailable"
    assert "configuration" not in response.text

    monkeypatch.setattr(settings, "pilot_mode_enabled", True, raising=False)
    assert client.post("/subscriptions/billing-portal", headers=headers).status_code == 503
    monkeypatch.setattr(settings, "pilot_mode_enabled", False, raising=False)
    monkeypatch.setattr(settings, "stripe_api_key", None)
    assert client.post("/subscriptions/billing-portal", headers=headers).status_code == 503
