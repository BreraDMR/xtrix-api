"""Client deposits through Stripe Connect (G3): Checkout on the platform, money to the salon's account.

Stripe is never called: Checkout, Refund calls are replaced. Webhooks are signed the way Stripe signs
them (t=..., v1=HMAC) and checked by the Stripe library itself.
"""
import hashlib
import hmac
import json
import time

import pytest
import stripe

from app.api.core.config import settings
from app.db.models.business_payment_account import BusinessPaymentAccount
from app.db.models.service_payment import ServicePaymentAttempt, ServicePaymentEvent
from app.db.models.visit import Visit
from tests.test_service_payments import _attempt, _book, _ok, deposit_salon  # noqa: F401  (fixture used by name)

WHSEC = "whsec_test_connect_secret"
ACCOUNT = "acct_salon1"


class FakeStripe:
    def __init__(self):
        self.sessions, self.refunds = {}, []

    def create_session(self, **kwargs):
        sid = f"cs_test_{len(self.sessions) + 1}"
        session = {"id": sid, "url": f"https://checkout.stripe.com/c/pay/{sid}", "payment_intent": f"pi_{sid}",
                   "amount_total": kwargs["line_items"][0]["price_data"]["unit_amount"],
                   "currency": kwargs["line_items"][0]["price_data"]["currency"], "kwargs": kwargs}
        self.sessions[sid] = session
        return session

    def retrieve_session(self, sid, **kwargs):
        return self.sessions[sid]

    def create_refund(self, **kwargs):
        self.refunds.append(kwargs)
        return {"id": f"re_{len(self.refunds)}", "status": "succeeded"}


@pytest.fixture
def connect_salon(deposit_salon, db, monkeypatch):  # noqa: F811
    fake = FakeStripe()
    monkeypatch.setattr(stripe.checkout.Session, "create", lambda **kw: fake.create_session(**kw))
    monkeypatch.setattr(stripe.checkout.Session, "retrieve", lambda sid, **kw: fake.retrieve_session(sid, **kw))
    monkeypatch.setattr(stripe.Refund, "create", lambda **kw: fake.create_refund(**kw))
    monkeypatch.setattr(settings, "service_payment_provider", "stripe_connect")
    monkeypatch.setattr(settings, "stripe_api_key", "sk_test_123")
    monkeypatch.setattr(settings, "stripe_connect_webhook_secret", WHSEC)
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "environment", "staging")
    db.add(BusinessPaymentAccount(business_id=deposit_salon["business"]["id"], provider="stripe", account_id=ACCOUNT,
                                  charges_enabled=True, payouts_enabled=True, details_submitted=True))
    db.commit()
    return {**deposit_salon, "fake": fake}


def _cents(attempt):
    return int((attempt.amount * 100).to_integral_value())


def _stripe_event(client, session, event_type, event_id, *, payment_status="paid", amount=None, secret=WHSEC):
    obj = {"id": session["id"], "object": "checkout.session", "payment_status": payment_status,
           "amount_total": session["amount_total"] if amount is None else amount, "currency": session["currency"],
           "payment_intent": session["payment_intent"], "metadata": session["kwargs"]["metadata"]}
    raw = json.dumps({"id": event_id, "object": "event", "type": event_type, "data": {"object": obj}}).encode()
    stamp = int(time.time())
    signature = hmac.new(secret.encode(), f"{stamp}.".encode() + raw, hashlib.sha256).hexdigest()
    return client.post("/public/booking/payments/webhooks/stripe", content=raw,
                       headers={"Stripe-Signature": f"t={stamp},v1={signature}", "Content-Type": "application/json"})


def test_the_deposit_goes_through_checkout_to_the_salons_account(client, db, connect_salon):
    booking = _ok(_book(client, connect_salon), "booking")
    attempt = _attempt(db, booking)
    assert (attempt.provider, attempt.merchant) == ("stripe_connect", ACCOUNT)
    session = connect_salon["fake"].sessions[attempt.provider_ref]
    assert booking["payment"]["checkout_url"] == session["url"]

    kwargs = session["kwargs"]
    assert kwargs["mode"] == "payment"
    price = kwargs["line_items"][0]["price_data"]
    assert price["unit_amount"] == _cents(attempt) and price["currency"] == attempt.currency.lower()
    # the salon is the seller and gets the money; the platform keeps no fee
    assert kwargs["payment_intent_data"]["transfer_data"] == {"destination": ACCOUNT}
    assert kwargs["payment_intent_data"]["on_behalf_of"] == ACCOUNT
    assert "application_fee_amount" not in kwargs["payment_intent_data"]
    assert kwargs["metadata"]["public_ref"] == attempt.public_ref
    assert kwargs["success_url"].startswith("http://localhost:3170/payment/return")
    # the Stripe page closes with the 30-minute slot hold, not after Stripe's default 24 hours
    assert 29 * 60 <= kwargs["expires_at"] - int(time.time()) <= 31 * 60


def test_a_signed_paid_event_confirms_the_visit_once(client, db, connect_salon):
    booking = _ok(_book(client, connect_salon), "booking")
    attempt = _attempt(db, booking)
    session = connect_salon["fake"].sessions[attempt.provider_ref]

    assert _stripe_event(client, session, "checkout.session.completed", "evt_1", secret="whsec_wrong").status_code == 400
    db.expire_all()
    assert db.get(Visit, booking["id"]).status == "awaiting_payment"

    first = _ok(_stripe_event(client, session, "checkout.session.completed", "evt_1"), "paid")
    assert first["status"] == "paid" and first["duplicate"] is False
    again = _ok(_stripe_event(client, session, "checkout.session.completed", "evt_1"), "replay")
    assert again["duplicate"] is True
    db.expire_all()
    assert db.get(Visit, booking["id"]).status == "planned"
    assert db.query(ServicePaymentEvent).count() == 1


def test_a_wrong_amount_or_an_expired_checkout_does_not_confirm(client, db, connect_salon):
    booking = _ok(_book(client, connect_salon), "booking")
    attempt = _attempt(db, booking)
    session = connect_salon["fake"].sessions[attempt.provider_ref]

    assert _stripe_event(client, session, "checkout.session.completed", "evt_2", amount=1).status_code == 400
    expired = _ok(_stripe_event(client, session, "checkout.session.expired", "evt_3", payment_status="unpaid"), "expired")
    assert expired["status"] == "failed"
    db.expire_all()
    assert db.get(Visit, booking["id"]).status == "cancelled"


def test_events_we_do_not_use_are_acknowledged_and_ignored(client, db, connect_salon):
    booking = _ok(_book(client, connect_salon), "booking")
    session = connect_salon["fake"].sessions[_attempt(db, booking).provider_ref]
    r = _stripe_event(client, session, "customer.created", "evt_4")
    assert r.status_code == 200
    db.expire_all()
    assert db.get(Visit, booking["id"]).status == "awaiting_payment"


def test_a_refund_takes_the_money_back_from_the_salon(client, db, connect_salon):
    booking = _ok(_book(client, connect_salon), "booking")
    attempt = _attempt(db, booking)
    session = connect_salon["fake"].sessions[attempt.provider_ref]
    _ok(_stripe_event(client, session, "checkout.session.completed", "evt_5"), "paid")

    refund = _ok(client.post(f"/businesses/me/service-payments/{attempt.id}/refunds",
                             json={"refund_key": "refund-connect-1", "amount": 5},
                             headers=connect_salon["headers"]), "refund")
    assert refund["amount"] == pytest.approx(5)
    [call] = connect_salon["fake"].refunds
    assert call["payment_intent"] == session["payment_intent"] and call["amount"] == 500
    assert call["reverse_transfer"] is True


def test_a_salon_without_a_ready_account_takes_no_deposit(client, db, connect_salon):
    db.query(BusinessPaymentAccount).update({BusinessPaymentAccount.charges_enabled: False})
    db.commit()
    booking = _ok(_book(client, connect_salon), "booking")
    assert booking.get("payment") is None
    assert db.query(ServicePaymentAttempt).count() == 0
    assert connect_salon["fake"].sessions == {}
