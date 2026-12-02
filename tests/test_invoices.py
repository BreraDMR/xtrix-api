"""Own invoices for every subscription payment: numbered series, snapshots, PDF, isolation."""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.api.core.config import settings
from app.db.models.business import Business
from tests.test_stripe_billing import billing, invoice  # noqa: F401 - shared webhook fixture


SELLER = {"invoice_seller_name": "Xtrix Test s.r.o.", "invoice_seller_address": "Dlouhá 1, 110 00 Praha 1",
          "invoice_seller_ico": "12345678"}


@pytest.fixture
def seller(monkeypatch):
    for key, value in SELLER.items():
        monkeypatch.setattr(settings, key, value)


@pytest.fixture
def salon(db, billing):  # noqa: F811
    owner = billing["owner"]
    business = Business(name="Salon Růže — Анна", business_type="salon", address="Náměstí Míru 5, Brno")
    db.add(business)
    db.flush()
    owner.business_id = business.id
    db.commit()
    return business


def paid(billing, invoice_id="in_test", amount=6200, kind="invoice.paid"):  # noqa: F811
    billing["send"]("customer.subscription.created")
    r = billing["send"](kind, invoice(id=invoice_id, amount_paid=amount, amount_due=amount))
    assert r.status_code == 200, r.text


def listed(client, billing):  # noqa: F811
    r = client.get("/subscriptions/invoices", headers=billing["headers"])
    assert r.status_code == 200, r.text
    return r.json()


def test_a_paid_stripe_invoice_gets_one_numbered_invoice_with_a_pdf(client, billing, salon, seller):  # noqa: F811
    paid(billing)
    paid(billing, kind="invoice.payment_succeeded")  # Stripe sends both for one payment
    invoices = listed(client, billing)
    assert len(invoices) == 1
    year = datetime.now(timezone.utc).year
    item = invoices[0]
    assert item["number"] == f"{year}000001"
    assert Decimal(item["total"]) == Decimal("62.00") and item["currency"] == "EUR"
    assert item["buyer"]["name"] == "Salon Růže — Анна"
    assert item["seller"]["ico"] == "12345678"
    r = client.get(f"/subscriptions/invoices/{item['id']}/pdf", headers=billing["headers"])
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF")
    assert f"{year}000001" in r.headers["content-disposition"]


def test_numbers_follow_each_other(client, billing, salon, seller):  # noqa: F811
    paid(billing, "in_one")
    paid(billing, "in_two")
    year = datetime.now(timezone.utc).year
    assert sorted(i["number"] for i in listed(client, billing)) == [f"{year}000001", f"{year}000002"]


def test_no_invoice_without_seller_details_or_for_a_zero_payment(client, billing, salon):  # noqa: F811
    paid(billing, "in_unconfigured")
    assert listed(client, billing) == []
    for key, value in SELLER.items():
        setattr(settings, key, value)
    try:
        paid(billing, "in_zero", amount=0)
        assert listed(client, billing) == []
    finally:
        for key in SELLER:
            setattr(settings, key, "")


def test_another_owner_cannot_see_or_download_the_invoice(client, billing, salon, seller, make_user, headers_for):  # noqa: F811
    paid(billing)
    invoice_id = listed(client, billing)[0]["id"]
    stranger = headers_for(make_user("business_owner"))
    assert client.get("/subscriptions/invoices", headers=stranger).json() == []
    assert client.get(f"/subscriptions/invoices/{invoice_id}/pdf", headers=stranger).status_code == 404
