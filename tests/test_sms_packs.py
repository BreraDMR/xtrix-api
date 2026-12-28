"""SMS packs: buying them, the gift, what is left and the warnings (XT-1230).

The catalogue lives on the server. A pack is paid once through Stripe Checkout and credited only by the signed
webhook, once per session. Stripe is a fake; PostgreSQL is real.
"""
import copy
import json
from datetime import timedelta
from decimal import Decimal

import pytest
import stripe
from pydantic import SecretStr

from app.api.core import sms_alerts, sms_balance, stripe_billing, telegram_bot
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.sms_balance import SmsBalance, SmsLedger
from app.db.models.subscription import Subscription
from tests.test_invoice_bank_transfer import ask, bank  # noqa: F401 - fixture
from tests.test_invoices import salon, seller  # noqa: F401 - fixtures
from tests.test_stripe_billing import billing, invoice  # noqa: F401 - fixture
from tests.test_stripe_checkout import checkout, sdk  # noqa: F401 - fixture

URL = "/businesses/me/sms"
KEY = "3b241101-e2bb-4255-8caf-4136c566a962"


@pytest.fixture
def shop(client, make_user, headers_for, monkeypatch):
    owner = make_user("business_owner")
    headers = headers_for(owner)
    business_id = client.post("/businesses/", json={"name": "Linie", "business_type": "salon"},
                              headers=headers).json()["id"]
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "stripe_api_key", "sk_test_mock")
    monkeypatch.setattr(settings, "stripe_webhook_secret", "whsec_mock")
    monkeypatch.setattr(settings, "frontend_url", "https://xtrix.cz")
    monkeypatch.setattr(settings, "bulkgate_application_id", "777")
    monkeypatch.setattr(settings, "bulkgate_application_token", SecretStr("platform-token"))
    monkeypatch.setattr(stripe.Webhook, "construct_event", lambda payload, *_: stripe.Event.construct_from(
        json.loads(payload), "sk_test_mock"))
    made = {}

    def create(**params):
        key = params.pop("idempotency_key")
        if key in made and made[key][0] != params:
            raise stripe.IdempotencyError("Keys for idempotent requests can only be used with the same parameters")
        made.setdefault(key, (copy.deepcopy(params), f"cs_{len(made) + 1}"))
        return sdk({"id": made[key][1], "url": f"https://pay.example/{made[key][1]}"})

    monkeypatch.setattr(stripe.checkout.Session, "create", create)
    return {"owner": owner, "headers": headers, "business_id": business_id, "made": made}


def _buy(client, shop, pack="sms_1000", key=KEY):
    return client.post(f"{URL}/checkout", json={"pack": pack, "client_request_id": key}, headers=shop["headers"])


def _paid(shop, pack="sms_1000", amount=149000, sid="cs_1", **changes):
    session = {"id": sid, "mode": "payment", "payment_status": "paid", "amount_total": amount, "currency": "czk",
               "metadata": {"env": stripe_billing.env_tag(), "user_id": str(shop["owner"].id),
                            "business_id": str(shop["business_id"]), "sms_pack": pack}}
    metadata = {**session["metadata"], **changes.pop("metadata", {})}
    return {**session, **changes, "metadata": metadata}


def _hook(client, session, kind="checkout.session.completed"):
    r = client.post("/subscriptions/webhooks/stripe", json={"id": "evt_1", "type": kind, "data": {"object": session}})
    assert r.status_code == 200, r.text


def _state(client, shop):
    r = client.get(URL, headers=shop["headers"])
    assert r.status_code == 200, r.text
    return r.json()


# what the owner sees


def test_an_untouched_salon_sees_the_packs_and_no_parts(client, shop):
    body = _state(client, shop)
    assert {key: body[key] for key in ("parts_left", "full_level", "low", "own_account", "delivery_enabled",
                                       "checkout_available", "spent_30d")} == {
        "parts_left": 0, "full_level": 0, "low": False, "own_account": False, "delivery_enabled": False,
        "checkout_available": True, "spent_30d": 0}
    assert [(p["code"], p["parts"], p["price"], p["currency"]) for p in body["packs"]] == [
        ("sms_300", 300, "490.00", "CZK"), ("sms_1000", 1000, "1490.00", "CZK"),
        ("sms_3000", 3000, "4190.00", "CZK"), ("sms_5000", 5000, "6490.00", "CZK")]


def test_what_is_left_and_spent(client, db, shop):
    sms_balance.top_up(db, shop["business_id"], "grant", 10)
    db.commit()
    for outbox_id in range(1, 10):
        sms_balance.reserve(db, shop["business_id"], outbox_id, 1)
    sms_balance.give_back(db, 1)
    db.commit()
    body = _state(client, shop)
    assert (body["parts_left"], body["full_level"], body["low"], body["spent_30d"]) == (2, 10, True, 8)


def test_the_journal_is_paged_and_keeps_our_side_to_ourselves(client, db, shop):
    _hook(client, _paid(shop))
    sms_balance.top_up(db, shop["business_id"], "grant", 5, note="internal remark")
    db.commit()
    sms_balance.reserve(db, shop["business_id"], 1, 1)
    r = client.get(f"{URL}/ledger", params={"per_page": 2}, headers=shop["headers"])
    assert r.status_code == 200
    body = r.json()
    assert (body["total"], body["page"], body["per_page"], body["pages"]) == (3, 1, 2, 2)
    assert [(row["kind"], row["parts"]) for row in body["items"]] == [("spend", -1), ("grant", 5)]
    last = client.get(f"{URL}/ledger", params={"per_page": 2, "page": 2}, headers=shop["headers"])
    [purchase] = last.json()["items"]
    assert (purchase["kind"], purchase["parts"], purchase["amount"], purchase["currency"]) == (
        "purchase", 1000, "1490.00", "CZK")
    assert "cs_1" not in r.text + last.text and "internal remark" not in r.text


@pytest.mark.parametrize("method,path", [("get", URL), ("get", f"{URL}/ledger"), ("post", f"{URL}/checkout")])
def test_only_the_owner_gets_in(client, db, shop, make_user, headers_for, method, path):
    body = {"json": {"pack": "sms_300", "client_request_id": KEY}} if method == "post" else {}
    assert getattr(client, method)(path, headers=headers_for(make_user("specialist")), **body).status_code == 403
    _hook(client, _paid(shop))
    other = make_user("business_owner")
    client.post("/businesses/", json={"name": "Jiny", "business_type": "salon"}, headers=headers_for(other))
    assert client.get(URL, headers=headers_for(other)).json()["parts_left"] == 0
    assert client.get(f"{URL}/ledger", headers=headers_for(other)).json()["total"] == 0


# checkout


def test_checkout_takes_the_price_from_the_server(client, shop):
    r = _buy(client, shop)
    assert r.status_code == 200, r.text
    assert r.json() == {"session_id": "cs_1", "url": "https://pay.example/cs_1"}
    [(params, _sid)] = shop["made"].values()
    [line] = params["line_items"]
    assert params["mode"] == "payment" and line["quantity"] == 1
    assert (line["price_data"]["unit_amount"], line["price_data"]["currency"]) == (149000, "czk")
    assert params["metadata"] == {"env": stripe_billing.env_tag(), "user_id": str(shop["owner"].id),
                                  "business_id": str(shop["business_id"]), "sms_pack": "sms_1000"}
    assert params["success_url"].startswith("https://xtrix.cz/app/subscription?")
    assert params["cancel_url"].startswith("https://xtrix.cz/app/subscription?")


def test_a_repeated_request_is_the_same_session(client, shop):
    assert _buy(client, shop).json() == _buy(client, shop).json()
    assert len(shop["made"]) == 1
    changed = _buy(client, shop, pack="sms_300")
    assert changed.status_code == 409 and len(shop["made"]) == 1
    assert _buy(client, shop, key=KEY.replace("3b", "4c")).json()["session_id"] == "cs_2"


@pytest.mark.parametrize("body", [{"pack": "sms_1", "client_request_id": KEY}, {"pack": "sms_300"},
                                  {"pack": "sms_300", "client_request_id": KEY, "price": 1}])
def test_checkout_refuses_what_it_does_not_sell(client, shop, body):
    assert client.post(f"{URL}/checkout", json=body, headers=shop["headers"]).status_code == 422


def test_the_pilot_and_missing_accounts_close_the_checkout(client, shop, monkeypatch):
    monkeypatch.setattr(settings, "bulkgate_application_id", "")
    assert _state(client, shop)["checkout_available"] is False
    r = _buy(client, shop)
    assert r.status_code == 503 and r.json()["error"]["detail"]["code"] == "sms_unavailable"
    monkeypatch.setattr(settings, "stripe_api_key", "")
    assert _buy(client, shop).status_code == 503
    monkeypatch.setattr(settings, "pilot_mode_enabled", True)
    r = _buy(client, shop)
    assert r.status_code == 503 and r.json()["error"]["detail"]["code"] == "pilot_checkout_unavailable"
    assert _state(client, shop)["checkout_available"] is False and shop["made"] == {}


def test_an_unpaid_sms_checkout_does_not_disturb_the_plan_checkout(checkout):  # noqa: F811
    first = checkout["post"]()
    remote = checkout["remote"]
    remote["sessions"]["cs_sms"] = {
        "id": "cs_sms", "mode": "payment", "status": "open", "url": "https://pay.example/cs_sms", "customer": "cus_1",
        "subscription": None, "payment_status": "unpaid", "metadata": {"sms_pack": "sms_300", "user_id": "1"}}
    again = checkout["post"]()
    assert first.status_code == again.status_code == 200 and first.json() == again.json()
    assert remote["expires"] == []


# crediting


@pytest.mark.parametrize("kind", ["checkout.session.completed", "checkout.session.async_payment_succeeded"])
def test_a_paid_session_is_credited_once(client, db, shop, kind):
    for _ in range(3):
        _hook(client, _paid(shop), kind)
    assert _state(client, shop)["parts_left"] == 1000
    row = db.query(SmsLedger).one()
    assert (row.kind, row.amount, row.currency, row.stripe_session_id) == ("purchase", Decimal("1490.00"), "CZK", "cs_1")
    _hook(client, _paid(shop, "sms_300", 49000, "cs_2"))
    body = _state(client, shop)
    assert body["parts_left"] == body["full_level"] == 1300


@pytest.mark.parametrize("changes", [
    {"payment_status": "unpaid"}, {"amount": 100}, {"currency": "eur"}, {"pack": "sms_9"},
    {"metadata": {"env": "elsewhere"}}, {"metadata": {"business_id": "999999"}}, {"metadata": {"business_id": "x"}},
    {"mode": "setup"},
])
def test_what_does_not_match_is_not_credited(client, db, shop, changes):
    _hook(client, _paid(shop, **changes))
    assert _state(client, shop)["parts_left"] == 0 and db.query(SmsLedger).count() == 0


def test_a_mismatch_is_logged_without_people(client, shop, monkeypatch):
    from app.api.core import sms_packs
    errors = []
    monkeypatch.setattr(sms_packs.logger, "error", lambda message, *args: errors.append(message % args if args else message))
    _hook(client, _paid(shop, amount=100, customer_details={"email": "jana@seznam.cz", "phone": "+420777555444"}))
    [error] = errors
    assert "cs_1" in error and "jana" not in error and "420" not in error


# the gift


def _gifts(db):
    db.expire_all()
    return [(row.business_id, row.parts) for row in db.query(SmsLedger).filter_by(kind="gift")]


def _salon(client, billing):  # noqa: F811
    return client.post("/businesses/", json={"name": "Linie", "business_type": "salon"},
                       headers=billing["headers"]).json()["id"]


def test_the_first_paid_invoice_brings_fifty_sms_once(client, db, billing):  # noqa: F811
    business_id = _salon(client, billing)
    billing["send"]("customer.subscription.created")
    assert _gifts(db) == []
    billing["send"]("invoice.payment_failed", invoice())
    assert _gifts(db) == []
    for kind in ("invoice.paid", "invoice.payment_succeeded", "invoice.paid"):
        assert billing["send"](kind, invoice()).status_code == 200
    assert _gifts(db) == [(business_id, 50)]
    billing["send"]("invoice.paid", invoice(id="in_next"))
    assert _gifts(db) == [(business_id, 50)] and sms_balance.parts_left(db, business_id) == 50


def test_a_first_bank_transfer_brings_the_gift_too(client, db, billing, salon, bank, make_user, headers_for):  # noqa: F811
    invoice_id = ask(client, billing).json()["id"]
    assert _gifts(db) == []
    r = client.post(f"/platform/invoices/{invoice_id}/paid", headers=headers_for(make_user("admin")))
    assert r.status_code == 200, r.text
    [(_business_id, parts)] = _gifts(db)
    assert parts == 50


def test_a_free_invoice_or_the_assistant_brings_nothing(client, db, billing):  # noqa: F811
    _salon(client, billing)
    billing["send"]("invoice.paid", invoice(amount_paid=0))
    assert _gifts(db) == []
    db.query(Subscription).filter_by(external_id="sub_test").update({"offer_code": "ai_starter_czk"})
    db.commit()
    billing["send"]("invoice.paid", invoice(id="in_ai"))
    assert _gifts(db) == []


def test_a_salon_that_paid_before_gets_no_late_gift(client, db, billing):  # noqa: F811
    billing["send"]("invoice.paid", invoice())
    _salon(client, billing)
    billing["send"]("invoice.paid", invoice(id="in_next"))
    assert _gifts(db) == []


# warnings


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(sms_alerts.notify, "_send_email",
                        lambda to, subject, body: sent.append((to, subject, body)) or True)
    return sent


def _set(db, shop, left):
    db.expire_all()
    db.get(SmsBalance, shop["business_id"]).parts_left = left
    db.commit()


def test_the_owner_is_warned_at_a_fifth_and_at_zero_once_a_top_up(client, db, shop, mails):
    _hook(client, _paid(shop))
    sms_alerts.run(db)
    _set(db, shop, 201)
    sms_alerts.run(db)
    assert mails == []
    _set(db, shop, 200)
    sms_alerts.run(db)
    sms_alerts.run(db)
    [(to, subject, body)] = mails
    assert to == shop["owner"].email and "200" in body and "Linie" in body and "/app/subscription" in body
    _set(db, shop, 0)
    sms_alerts.run(db)
    sms_alerts.run(db)
    assert len(mails) == 2 and mails[1][1] != subject
    _hook(client, _paid(shop, sid="cs_2"))
    sms_alerts.run(db)
    assert len(mails) == 2
    _set(db, shop, 100)
    sms_alerts.run(db)
    assert len(mails) == 3


def test_running_out_in_one_go_sends_one_warning(client, db, shop, mails):
    _hook(client, _paid(shop))
    _set(db, shop, 0)
    sms_alerts.run(db)
    sms_alerts.run(db)
    assert len(mails) == 1


def test_a_warning_that_did_not_leave_is_tried_again(client, db, shop, mails, monkeypatch):
    _hook(client, _paid(shop))
    _set(db, shop, 100)
    working = sms_alerts.notify._send_email
    monkeypatch.setattr(sms_alerts.notify, "_send_email", lambda *_args: False)
    assert sms_alerts.run(db) == 0
    monkeypatch.setattr(sms_alerts.notify, "_send_email", working)
    assert sms_alerts.run(db) == 1 and len(mails) == 1


def test_an_owner_with_the_bot_is_told_there(client, db, shop, mails, monkeypatch):
    _hook(client, _paid(shop))
    _set(db, shop, 0)

    class Link:
        chat_id = 4242

    monkeypatch.setattr(telegram_bot, "link_of", lambda *_args: Link)
    assert sms_alerts.run(db) == 1 and mails == []
    row = db.query(NotificationOutbox).filter_by(channel="telegram", recipient="4242").one()
    assert "Linie" in row.payload["text"] and "SMS" in row.payload["text"]


@pytest.mark.parametrize("language", ["en", "ru", "cs", "pl", "de"])
@pytest.mark.parametrize("reason", ["low", "empty"])
def test_every_language_has_its_own_words(language, reason):
    subject, body = sms_alerts.render(language, "Linie", reason, 200, "https://xtrix.cz/app/subscription")
    assert "Linie" in body and "SMS" in subject and "{" not in subject + body
    if language != "en":
        assert (subject, body) != sms_alerts.render("en", "Linie", reason, 200, "https://xtrix.cz/app/subscription")


def test_both_job_runners_have_it():
    import importlib.util
    from pathlib import Path

    from app import worker
    spec = importlib.util.spec_from_file_location("run_jobs", Path(__file__).resolve().parents[1] / "scripts/run_jobs.py")
    jobs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(jobs)
    assert "sms_balance" in worker.FREQUENT and "sms_balance" in jobs.FREQUENT
