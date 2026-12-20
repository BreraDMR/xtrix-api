"""I3: paying the subscription by bank transfer against an invoice.

The owner asks for an invoice instead of a card; the subscription works until the invoice is due (14 days),
then the CRM is read-only until a platform admin marks the invoice paid. Off without the platform's bank
account in the settings and in the pilot.
"""
from datetime import timedelta

import pytest

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.invoice import Invoice
from app.db.models.subscription import Subscription
from tests.test_invoices import salon, seller  # noqa: F401 - shared fixtures
from tests.test_stripe_billing import billing  # noqa: F401


@pytest.fixture
def bank(monkeypatch, seller):  # noqa: F811
    monkeypatch.setattr(settings, "invoice_bank_account", "CZ65 0800 0000 1920 0014 5399")
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)


def ask(client, billing):  # noqa: F811
    return client.post("/subscriptions/bank-transfer", json={"plan_id": billing["plan"].id},
                       headers=billing["headers"])


def access(client, billing):  # noqa: F811
    return client.get("/subscriptions/access", headers=billing["headers"]).json()


def test_the_owner_gets_an_invoice_and_works_until_it_is_due(client, db, billing, salon, bank):  # noqa: F811
    r = ask(client, billing)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["paid_at"] is None and body["method"] == "bank_transfer"
    assert body["bank_account"] == "CZ65 0800 0000 1920 0014 5399"
    invoice = db.get(Invoice, body["id"])
    assert (invoice.due_on - invoice.issued_on).days == 14
    assert invoice.total == billing["plan"].price or float(invoice.total) == float(billing["plan"].price)
    assert access(client, billing)["crm_mode"] == "full"


def test_unpaid_after_the_due_date_means_read_only(client, db, billing, salon, bank):  # noqa: F811
    ask(client, billing)
    for sub in db.query(Subscription).filter_by(user_id=billing["owner"].id):
        # the signup trial ended long ago too, or it alone would keep the CRM open
        if sub.is_trial:
            sub.trial_end = utcnow() - timedelta(days=30)
        else:
            sub.current_period_end = utcnow() - timedelta(days=1)
    db.commit()
    assert access(client, billing)["crm_mode"] == "read_only"


def test_an_admin_marks_it_paid_and_the_period_runs_from_the_issue(  # noqa: F811
        client, db, billing, salon, bank, make_user, headers_for):  # noqa: F811
    invoice_id = ask(client, billing).json()["id"]
    admin = headers_for(make_user("admin"))
    unpaid = client.get("/platform/invoices/unpaid", headers=admin)
    assert unpaid.status_code == 200 and [row["id"] for row in unpaid.json()] == [invoice_id]

    r = client.post(f"/platform/invoices/{invoice_id}/paid", headers=admin)
    assert r.status_code == 200, r.text
    db.expire_all()
    invoice = db.get(Invoice, invoice_id)
    sub = db.query(Subscription).filter_by(user_id=billing["owner"].id, provider="bank_transfer").one()
    assert invoice.paid_at is not None
    assert (sub.current_period_end.date() - invoice.issued_on).days == billing["plan"].period_days
    assert client.get("/platform/invoices/unpaid", headers=admin).json() == []
    # marking twice changes nothing
    assert client.post(f"/platform/invoices/{invoice_id}/paid", headers=admin).status_code == 409


def test_only_a_platform_admin_marks_payments(client, billing, salon, bank):  # noqa: F811
    invoice_id = ask(client, billing).json()["id"]
    assert client.get("/platform/invoices/unpaid", headers=billing["headers"]).status_code == 403
    assert client.post(f"/platform/invoices/{invoice_id}/paid", headers=billing["headers"]).status_code == 403


def test_one_unpaid_invoice_at_a_time(client, billing, salon, bank):  # noqa: F811
    assert ask(client, billing).status_code == 200
    assert ask(client, billing).status_code == 409


def test_off_without_a_bank_account_or_in_the_pilot(client, billing, salon, seller, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "invoice_bank_account", "")
    assert ask(client, billing).status_code == 503
    monkeypatch.setattr(settings, "invoice_bank_account", "CZ65 0800 0000 1920 0014 5399")
    monkeypatch.setattr(settings, "pilot_mode_enabled", True)
    assert ask(client, billing).status_code == 503


def test_the_invoice_says_how_to_pay(client, db, billing, salon, bank):  # noqa: F811
    invoice_id = ask(client, billing).json()["id"]
    invoice = db.get(Invoice, invoice_id)
    # the PDF prints the seller snapshot; its text is compressed and subset, so check the snapshot
    assert invoice.seller["bank_account"] == "CZ65 0800 0000 1920 0014 5399"
    pdf = client.get(f"/subscriptions/invoices/{invoice_id}/pdf", headers=billing["headers"]).content
    assert pdf.startswith(b"%PDF")
