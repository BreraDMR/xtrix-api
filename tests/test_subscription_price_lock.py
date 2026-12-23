"""R23: the subscription price does not change without warning (Damir's decision 23.12).

The price a payer pays is locked for the plan they pay for. When a platform admin raises the plan's price, new
salons pay the new price at once; every payer with a locked price gets one letter and keeps the old price until
the first renewal at least 60 days later. Renewal by invoice and by card count the same way; a cut in the price
needs no notice and comes with the next renewal.
"""
from datetime import timedelta
from decimal import Decimal

import pytest

from app.api.core import notification_templates, subscription_prices
from app.api.core.clock import utcnow
from app.db.models.invoice import Invoice
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.subscription import Subscription
from app.db.models.subscription_price_lock import SubscriptionPriceLock
from tests.test_invoice_bank_transfer import ask, bank  # noqa: F401 - shared fixtures
from tests.test_invoices import salon, seller  # noqa: F401
from tests.test_stripe_billing import billing  # noqa: F401


def _admin(make_user, headers_for):
    return headers_for(make_user("admin"))


def _set_price(client, admin, plan, price):
    r = client.put(f"/subscriptions/plans/{plan.id}", json={"price": price}, headers=admin)
    assert r.status_code == 200, r.text
    return r.json()


def _notices(db, user_id):
    db.expire_all()
    return db.query(NotificationOutbox).filter(NotificationOutbox.user_id == user_id,
                                               NotificationOutbox.kind == subscription_prices.NOTICE_KIND).all()


def _lock(db, user_id, plan_id):
    db.expire_all()
    return db.query(SubscriptionPriceLock).filter_by(user_id=user_id, plan_id=plan_id).one()


def test_paying_locks_the_price_and_a_rise_waits_for_the_first_renewal_after_60_days(
        client, db, billing, salon, bank, make_user, headers_for):  # noqa: F811
    plan, owner = billing["plan"], billing["owner"]
    old = Decimal(str(plan.price)).quantize(Decimal("0.01"))
    assert ask(client, billing).status_code == 200
    assert _lock(db, owner.id, plan.id).price == old

    # the plan renews every period_days from the current period end
    sub = db.query(Subscription).filter_by(user_id=owner.id, provider="bank_transfer").one()
    sub.current_period_end = utcnow() + timedelta(days=10)
    db.commit()
    new = old + Decimal("100")
    before = utcnow()
    body = _set_price(client, _admin(make_user, headers_for), plan, float(new))
    assert Decimal(str(body["price"])) == new                       # new salons: the new price at once

    lock = _lock(db, owner.id, plan.id)
    assert lock.price == old and lock.next_price == new
    assert lock.next_price_from >= before + timedelta(days=60)
    # the first renewal on or after the 60 days: +10, +10+N, ... days
    step = timedelta(days=plan.period_days)
    expected = sub.current_period_end
    while expected < before + timedelta(days=60):
        expected += step
    assert abs((lock.next_price_from - expected).total_seconds()) < 5

    notices = _notices(db, owner.id)
    assert len(notices) == 1
    assert notices[0].payload["old_price"] == str(old) and notices[0].payload["new_price"] == str(new)
    message = notification_templates.render_outbox_notification(db, notices[0])
    assert str(new).replace(".", ",") in message.text or str(new) in message.text
    assert lock.next_price_from.strftime("%d.%m.%Y") in message.text

    # the same price again is no new change and no second letter
    _set_price(client, _admin(make_user, headers_for), plan, float(new))
    assert len(_notices(db, owner.id)) == 1

    # until then the payer pays the old price, from then on the new one
    assert subscription_prices.price_for(db, owner.id, plan) == old
    assert subscription_prices.price_for(db, owner.id, plan, now=lock.next_price_from) == new
    db.commit()
    assert _lock(db, owner.id, plan.id).price == new and _lock(db, owner.id, plan.id).next_price is None


def test_a_new_payer_pays_the_new_price_and_the_old_one_keeps_theirs_on_the_invoice(
        client, db, billing, salon, bank, make_user, headers_for):  # noqa: F811
    plan, owner = billing["plan"], billing["owner"]
    old = Decimal(str(plan.price)).quantize(Decimal("0.01"))
    first = ask(client, billing).json()
    db.get(Invoice, first["id"]).paid_at = utcnow()
    db.commit()
    _set_price(client, _admin(make_user, headers_for), plan, float(old + 50))
    # the next invoice of the same payer: still the locked price
    db.query(Invoice).filter_by(user_id=owner.id).update({Invoice.paid_at: utcnow()})
    db.commit()
    again = ask(client, billing)
    assert again.status_code == 200, again.text
    assert Decimal(str(db.get(Invoice, again.json()["id"]).total)) == old

    newcomer = make_user("business_owner")
    price = subscription_prices.price_for(db, newcomer.id, plan)
    assert price == old + 50


def test_a_cut_needs_no_letter_and_comes_with_the_next_renewal(client, db, billing, salon, bank,  # noqa: F811
                                                                make_user, headers_for):
    plan, owner = billing["plan"], billing["owner"]
    old = Decimal(str(plan.price)).quantize(Decimal("0.01"))
    ask(client, billing)
    _set_price(client, _admin(make_user, headers_for), plan, float(old - 10))
    assert _notices(db, owner.id) == []
    assert subscription_prices.price_for(db, owner.id, plan) == old - 10


def test_a_card_subscription_gets_the_new_price_in_stripe_just_before_that_renewal(
        client, db, billing, make_user, headers_for):  # noqa: F811
    from app.api.core import stripe_billing
    plan, owner = billing["plan"], billing["owner"]
    old = Decimal(str(plan.price)).quantize(Decimal("0.01"))
    sub = stripe_billing.sync_subscription(db, billing["remote"])
    db.commit()
    assert _lock(db, owner.id, plan.id).price == old
    _set_price(client, _admin(make_user, headers_for), plan, float(old + 100))
    lock = _lock(db, owner.id, plan.id)
    calls = []

    def modify(external_id, amount_minor, currency, interval):
        calls.append((external_id, amount_minor, currency, interval))

    # far from that renewal: nothing yet
    assert subscription_prices.apply_due_card_prices(db, modify=modify)["changed"] == 0
    assert calls == []
    # the renewal that brings the new price is two days away
    db.get(Subscription, sub.id).current_period_end = lock.next_price_from
    db.commit()
    stats = subscription_prices.apply_due_card_prices(db, modify=modify, now=lock.next_price_from - timedelta(days=2))
    assert stats["changed"] == 1
    assert calls == [("sub_test", int((old + 100) * 100), (plan.currency or "eur").lower(), "month")]
    assert _lock(db, owner.id, plan.id).price == old + 100
    # done once
    assert subscription_prices.apply_due_card_prices(db, modify=modify, now=lock.next_price_from - timedelta(days=1))["changed"] == 0


@pytest.mark.parametrize("language", ["en", "ru", "cs", "pl", "de"])
def test_the_letter_names_both_prices_and_the_date(db, language):
    row = NotificationOutbox(kind=subscription_prices.NOTICE_KIND, event_key=f"t:price:{language}", channel="email",
                             recipient="owner@example.com", language=language,
                             payload={"name": "Jana", "plan": "Standard", "old_price": "400.00", "new_price": "500.00",
                                      "currency": "CZK", "from": "01.03.2027"})
    message = subscription_prices.render(row)
    assert "400" in message.text and "500" in message.text and "01.03.2027" in message.text and "CZK" in message.text
