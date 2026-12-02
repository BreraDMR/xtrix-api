"""Several environments (production, staging) share one Stripe test account and get every event.

Stripe objects carry the environment that made them in ``metadata.env``. A server never adopts a
customer or a subscription of another environment, even when its ``metadata.user_id`` matches one
of its own users: ids repeat across databases.
"""
import pytest

from app.api.core import stripe_billing
from app.api.core.config import settings
from app.db.models.subscription import Subscription
from tests.test_stripe_billing import billing  # noqa: F401  (fixture used by name)
from tests.test_stripe_checkout import checkout  # noqa: F401  (fixture used by name)


@pytest.fixture(autouse=True)
def this_env(monkeypatch):
    monkeypatch.setattr(settings, "stripe_env", "staging")
    monkeypatch.setattr(settings, "stripe_accept_untagged", False)


def _stripe_subs(db):
    db.expire_all()
    return db.query(Subscription).filter_by(provider="stripe").all()


def test_the_tag_falls_back_to_the_frontend_host(monkeypatch):
    monkeypatch.setattr(settings, "stripe_env", "")
    monkeypatch.setattr(settings, "frontend_url", "https://xtrix-crm.vercel.app")
    assert stripe_billing.env_tag() == "xtrix-crm.vercel.app"


@pytest.mark.parametrize("env", ["production", None])
def test_a_subscription_of_another_environment_is_ignored(db, billing, env):  # noqa: F811
    metadata = billing["remote"]["metadata"]
    metadata.pop("env", None)
    if env:
        metadata["env"] = env
    assert billing["send"]("customer.subscription.updated").status_code == 200
    assert _stripe_subs(db) == []


def test_a_subscription_of_this_environment_is_taken(db, billing):  # noqa: F811
    billing["remote"]["metadata"]["env"] = "staging"
    assert billing["send"]("customer.subscription.updated").status_code == 200
    assert len(_stripe_subs(db)) == 1


def test_untagged_subscriptions_only_when_allowed(db, billing, monkeypatch):  # noqa: F811
    billing["remote"]["metadata"].pop("env", None)
    monkeypatch.setattr(settings, "stripe_accept_untagged", True)
    billing["send"]("customer.subscription.updated")
    assert len(_stripe_subs(db)) == 1


def test_checkout_never_reuses_a_customer_of_another_environment(db, checkout):  # noqa: F811
    user_id = str(checkout["user"].id)
    checkout["remote"]["customers"]["cus_prod"] = {
        "id": "cus_prod", "email": "someone@example.com", "metadata": {"user_id": user_id, "env": "production"}}
    checkout["remote"]["customers"]["cus_old"] = {
        "id": "cus_old", "email": "someone@example.com", "metadata": {"user_id": user_id}}

    response = checkout["post"]()
    assert response.status_code == 200, response.text
    [created] = checkout["remote"]["creates"]
    assert created["customer"] not in ("cus_prod", "cus_old")
    customer = checkout["remote"]["customers"][created["customer"]]
    assert customer["metadata"] == {"user_id": user_id, "env": "staging"}
    # the session and the subscription it makes say where they belong
    assert created["metadata"]["env"] == "staging"
    assert created["subscription_data"]["metadata"]["env"] == "staging"


def test_a_live_subscription_of_another_environment_does_not_block_checkout(db, checkout):  # noqa: F811
    first = checkout["post"]()
    assert first.status_code == 200
    sid = first.json()["session_id"]
    checkout["pay"](sid)
    sub_id = "sub_" + sid
    checkout["remote"]["subscriptions"][sub_id]["metadata"] = {
        **checkout["remote"]["subscriptions"][sub_id]["metadata"], "env": "production"}
    checkout["remote"]["sessions"][sid]["metadata"]["env"] = "production"

    again = checkout["post"](checkout["plans"][1].id)
    assert again.status_code == 200, again.text
    assert _stripe_subs(db) == []
