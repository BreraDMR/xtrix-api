"""I2: the salon's own invoice details (legal name, address, IČO, DIČ) go into the buyer of every new invoice.

An owner with several salons (N3) pays one subscription; the buyer is their first salon, not whichever one
they happen to be working in when Stripe reports the payment.
"""
from app.db.models.business import Business
from tests.test_invoices import listed, paid, salon, seller  # noqa: F401 - shared fixtures
from tests.test_stripe_billing import billing, invoice  # noqa: F401


DETAILS = {"billing_name": "Růže s.r.o.", "billing_address": "Náměstí Míru 5\n602 00 Brno",
           "ico": "87654321", "dic": "CZ87654321"}


def test_the_owner_saves_invoice_details(client, billing, salon):  # noqa: F811
    r = client.put(f"/businesses/{salon.id}", json=DETAILS, headers=billing["headers"])
    assert r.status_code == 200, r.text
    assert {key: r.json()[key] for key in DETAILS} == DETAILS


def test_new_invoices_carry_them(client, billing, salon, seller):  # noqa: F811
    client.put(f"/businesses/{salon.id}", json=DETAILS, headers=billing["headers"])
    paid(billing)
    buyer = listed(client, billing)[0]["buyer"]
    assert {key: buyer[key] for key in ("name", "address", "ico", "dic")} == {"name": "Růže s.r.o.", "address": "Náměstí Míru 5\n602 00 Brno", "ico": "87654321",
                     "dic": "CZ87654321"}


def test_without_details_the_salon_name_and_address_are_used(client, billing, salon, seller):  # noqa: F811
    paid(billing)
    buyer = listed(client, billing)[0]["buyer"]
    assert buyer["name"] == "Salon Růže — Анна" and buyer["address"] == "Náměstí Míru 5, Brno"
    assert not buyer.get("ico") and not buyer.get("dic")


def test_the_buyer_is_the_first_salon_of_the_owner(client, db, billing, salon, seller):  # noqa: F811
    salon.owner_user_id = billing["owner"].id
    second = Business(name="Second Branch", business_type="salon", owner_user_id=billing["owner"].id)
    db.add(second)
    db.flush()
    billing["owner"].business_id = second.id
    db.commit()
    paid(billing)
    assert listed(client, billing)[0]["buyer"]["name"] == "Salon Růže — Анна"


def test_odd_numbers_are_refused(client, billing, salon):  # noqa: F811
    for bad in ({"ico": "12 34<script>"}, {"ico": "1" * 21}, {"dic": "x" * 21}):
        assert client.put(f"/businesses/{salon.id}", json=bad, headers=billing["headers"]).status_code == 422
