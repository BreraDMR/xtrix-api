"""W44: QR payment for euro accounts outside CZ - the EPC QR code (GiroCode), on top of R21's SPD.

German and other SEPA banks read EPC, not the Czech SPD. A salon in euro with an IBAN outside CZ gets an EPC code:
BCD / 002 / UTF-8 / SCT, no BIC (allowed inside the EEA since version 002), the salon's name, IBAN, EUR amount
and the visit number as the transfer text. Czech accounts keep SPD, in crowns or in euro.
"""
from decimal import Decimal

from app.api.core import spd_payment
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok, _salon
from tests.test_spd_payment import IBAN as CZ_IBAN, _reminder

DE_IBAN = "DE89370400440532013000"


def test_epc_text():
    text = spd_payment.epc_text(DE_IBAN, Decimal("450"), 1234, "Salon Müller")
    assert text == "BCD\n002\n1\nSCT\n\nSalon Müller\nDE89370400440532013000\nEUR450.00\n\n\n1234"
    assert spd_payment.epc_text(DE_IBAN, Decimal("1"), 1, "x" * 90).split("\n")[5] == "x" * 70


def _euro_salon(client, make_user, headers_for, name, iban):
    salon = _salon(client, make_user, headers_for, name)
    _ok(client.put(f"/businesses/{salon['business']['id']}", json={"currency": "EUR", "payment_iban": iban},
                   headers=salon["headers"]), "eur")
    start, _day = _local_utc(days_ahead=3)
    booked = _ok(_book(client, salon, _body(salon, start, f"{name.lower()}-guest")), "booking")
    page = _ok(client.get("/public/booking-management", headers={"X-Booking-Token": booked["manage_token"]}), "page")
    return salon, booked, page["bank_payment"]


def test_a_german_account_gets_the_epc_code(client, make_user, headers_for):
    _salon_, booked, payment = _euro_salon(client, make_user, headers_for, "Berlin", DE_IBAN)
    assert payment["qr_format"] == "epc" and payment["currency"] == "EUR"
    assert payment["spd"].startswith(f"BCD\n002\n1\nSCT\n\n")
    assert payment["spd"].endswith(f"\n{DE_IBAN}\nEUR{Decimal(payment['amount']):.2f}\n\n\n{booked['id']}")


def test_a_czech_account_in_euro_keeps_spd(client, make_user, headers_for):
    _salon_, _booked, payment = _euro_salon(client, make_user, headers_for, "Brno", CZ_IBAN)
    assert payment["qr_format"] == "spd" and payment["spd"].startswith(f"SPD*1.0*ACC:{CZ_IBAN}*")


def test_the_reminder_speaks_of_a_reference_not_a_variable_symbol(client, make_user, headers_for, db):
    salon, booked, _payment = _euro_salon(client, make_user, headers_for, "Munich", DE_IBAN)
    message = _reminder(db, salon["business"]["id"], booked["id"])
    assert DE_IBAN in message.text and f"reference {booked['id']}" in message.text
    assert "variable symbol" not in message.text and len(message.images) == 1
