"""A salon connects its own Stripe Express account to take client deposits (G3).

Stripe is never called: Account and AccountLink calls are replaced. Only test keys are accepted,
and production stays off whatever the settings say.
"""
import pytest
import stripe

from app.api.core.config import settings
from app.db.models.business_payment_account import BusinessPaymentAccount


class FakeStripe:
    def __init__(self):
        self.created, self.links, self.accounts = [], [], {}

    def create_account(self, **kwargs):
        self.created.append(kwargs)
        acct = {"id": f"acct_test{len(self.created)}", "charges_enabled": False, "payouts_enabled": False,
                "details_submitted": False}
        self.accounts[acct["id"]] = acct
        return acct

    def create_link(self, **kwargs):
        self.links.append(kwargs)
        return {"url": f"https://connect.stripe.com/setup/e/{kwargs['account']}/x", "expires_at": 1_900_000_000}

    def retrieve(self, account_id, **kwargs):
        return self.accounts[account_id]


@pytest.fixture
def fake(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(stripe.Account, "create", lambda **kw: fake.create_account(**kw))
    monkeypatch.setattr(stripe.Account, "retrieve", lambda account_id, **kw: fake.retrieve(account_id, **kw))
    monkeypatch.setattr(stripe.AccountLink, "create", lambda **kw: fake.create_link(**kw))
    monkeypatch.setattr(settings, "service_payment_provider", "stripe_connect")
    monkeypatch.setattr(settings, "stripe_api_key", "sk_test_123")
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "environment", "staging")
    monkeypatch.setattr(settings, "frontend_url", "https://crm.example.com")
    return fake


@pytest.fixture
def owner(client, make_user, headers_for):
    user = make_user("business_owner")
    headers = headers_for(user)
    r = client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers)
    assert r.status_code in (200, 201), r.text
    return {"user": user, "headers": headers, "business_id": r.json()["id"]}


def test_the_owner_gets_a_stripe_onboarding_link_once_per_salon(client, db, fake, owner):
    status = client.get("/payments/connect", headers=owner["headers"]).json()
    assert status == {"available": True, "connected": False, "charges_enabled": False,
                      "payouts_enabled": False, "details_submitted": False}

    first = client.post("/payments/connect/onboarding", headers=owner["headers"])
    assert first.status_code == 200, first.text
    assert first.json()["url"].startswith("https://connect.stripe.com/")
    again = client.post("/payments/connect/onboarding", headers=owner["headers"])
    assert again.status_code == 200

    # one Express account per salon, reused for every new link
    assert len(fake.created) == 1 and fake.created[0]["type"] == "express"
    assert fake.created[0]["metadata"] == {"business_id": str(owner["business_id"])}
    assert [link["account"] for link in fake.links] == ["acct_test1", "acct_test1"]
    assert fake.links[0]["return_url"].startswith("https://crm.example.com/app/business")
    row = db.query(BusinessPaymentAccount).one()
    assert (row.business_id, row.account_id) == (owner["business_id"], "acct_test1")


def test_status_follows_stripe(client, fake, owner):
    client.post("/payments/connect/onboarding", headers=owner["headers"])
    fake.accounts["acct_test1"].update(charges_enabled=True, payouts_enabled=True, details_submitted=True)
    status = client.get("/payments/connect", headers=owner["headers"]).json()
    assert status["connected"] is True and status["charges_enabled"] is True and status["payouts_enabled"] is True


@pytest.mark.parametrize("role", ["specialist", "employee", "admin"])
def test_only_a_salon_owner_connects_payments(client, fake, make_user, headers_for, role):
    r = client.post("/payments/connect/onboarding", headers=headers_for(make_user(role)))
    assert r.status_code == 403
    assert fake.created == []


@pytest.mark.parametrize("setting, value", [
    ("stripe_api_key", "sk_live_123"),  # live keys need Damir's yes (law 11)
    ("stripe_api_key", ""),
    ("service_payment_provider", "sandbox"),
    ("pilot_mode_enabled", True),
])
def test_connect_stays_off_without_a_test_key_and_the_provider(client, fake, owner, monkeypatch, setting, value):
    monkeypatch.setattr(settings, setting, value)
    assert client.get("/payments/connect", headers=owner["headers"]).json()["available"] is False
    assert client.post("/payments/connect/onboarding", headers=owner["headers"]).status_code == 503
    assert fake.created == []
