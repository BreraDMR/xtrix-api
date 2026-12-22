"""R21: QR payment (SPD, "QR platba") to the salon's own IBAN, on the booking page and in the reminder.

No provider and no check that the money came: the salon gives its account, the guest's bank app
reads the amount and the visit number (variable symbol) from the code.
"""
import base64
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from app.api.core import notification_templates, spd_payment
from app.db.models.notification_outbox import NotificationOutbox
from tests.test_public_booking_acceptance import _body, _book, _local_utc, _ok, _salon

IBAN = "CZ6508000000192000145399"


def test_iban_check_and_spd_text():
    assert spd_payment.clean_iban("cz65 0800 0000 1920 0014 5399") == IBAN
    assert spd_payment.clean_iban("CZ6508000000192000145398") is None  # wrong check digits
    assert spd_payment.clean_iban("not an iban") is None
    text = spd_payment.spd_text(IBAN, Decimal("450"), "CZK", 1234, "Salon * Nova")
    assert text == "SPD*1.0*ACC:CZ6508000000192000145399*AM:450.00*CC:CZK*X-VS:1234*RN:SALON NOVA"


def test_amount_left_after_a_paid_deposit():
    assert spd_payment.amount_due(Decimal("450"), None) == Decimal("450.00")
    paid = SimpleNamespace(status="paid", remaining_amount=Decimal("300.00"))
    assert spd_payment.amount_due(Decimal("450"), paid) == Decimal("300.00")
    # a payment still on its way: no second way to pay
    assert spd_payment.amount_due(Decimal("450"), SimpleNamespace(status="pending", remaining_amount=Decimal("300"))) is None
    assert spd_payment.amount_due(Decimal("450"), SimpleNamespace(status="paid", remaining_amount=Decimal("0"))) is None
    assert spd_payment.amount_due(None, None) is None


def _czk_salon(client, make_user, headers_for, name):
    salon = _salon(client, make_user, headers_for, name)
    _ok(client.put(f"/businesses/{salon['business']['id']}", json={"currency": "CZK"}, headers=salon["headers"]), "czk")
    return salon


def test_the_salon_sets_its_iban(client, make_user, headers_for):
    salon = _czk_salon(client, make_user, headers_for, "Ibanset")
    url = f"/businesses/{salon['business']['id']}"
    assert client.put(url, json={"payment_iban": "CZ6508000000192000145398"}, headers=salon["headers"]).status_code == 422
    body = _ok(client.put(url, json={"payment_iban": "cz65 0800 0000 1920 0014 5399"}, headers=salon["headers"]), "iban")
    assert body["payment_iban"] == IBAN
    assert _ok(client.put(url, json={"payment_iban": ""}, headers=salon["headers"]), "off")["payment_iban"] is None


def test_the_booking_page_shows_the_qr_only_with_an_iban(client, make_user, headers_for):
    salon = _czk_salon(client, make_user, headers_for, "Qrpage")
    start, _day = _local_utc(days_ahead=3)
    booked = _ok(_book(client, salon, _body(salon, start, "qr-guest")), "booking")
    token = {"X-Booking-Token": booked["manage_token"]}
    assert _ok(client.get("/public/booking-management", headers=token), "summary")["bank_payment"] is None

    _ok(client.put(f"/businesses/{salon['business']['id']}", json={"payment_iban": IBAN}, headers=salon["headers"]), "iban")
    payment = _ok(client.get("/public/booking-management", headers=token), "summary")["bank_payment"]
    assert payment["iban"] == IBAN
    assert Decimal(payment["amount"]) == Decimal("450.00") and payment["currency"] == "CZK"
    assert payment["variable_symbol"] == str(booked["id"])
    assert payment["spd"].startswith(f"SPD*1.0*ACC:{IBAN}*AM:450.00*CC:CZK*X-VS:{booked['id']}*")
    assert base64.b64decode(payment["qr_png_base64"])[:8] == b"\x89PNG\r\n\x1a\n"


def test_no_qr_in_a_currency_banks_here_do_not_take(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Dollars")
    _ok(client.put(f"/businesses/{salon['business']['id']}", json={"currency": "USD", "payment_iban": IBAN},
                   headers=salon["headers"]), "usd")
    start, _day = _local_utc(days_ahead=3)
    booked = _ok(_book(client, salon, _body(salon, start, "usd-guest")), "booking")
    summary = _ok(client.get("/public/booking-management", headers={"X-Booking-Token": booked["manage_token"]}), "s")
    assert summary["bank_payment"] is None


def _reminder(db, business_id, visit_id, channel="email"):
    row = NotificationOutbox(business_id=business_id, visit_id=visit_id, kind="booking_reminder",
                             event_key=f"t:spd:{channel}:{datetime.utcnow().timestamp()}", channel=channel,
                             recipient="guest@example.com" if channel == "email" else "12345", language="en",
                             payload={"business_name": "Qr Salon", "client_name": "Guest", "service_name": "Cut",
                                      "business_timezone": "Europe/Prague",
                                      "start": (datetime.utcnow() + timedelta(days=3)).isoformat()})
    db.add(row)
    db.flush()
    return notification_templates.render_outbox_notification(db, row)


def test_the_reminder_carries_the_payment_and_the_qr(client, make_user, headers_for, db):
    salon = _czk_salon(client, make_user, headers_for, "Qrmail")
    start, _day = _local_utc(days_ahead=3)
    booked = _ok(_book(client, salon, _body(salon, start, "qr-mail-guest")), "booking")
    business_id = salon["business"]["id"]
    plain = _reminder(db, business_id, booked["id"])
    assert IBAN not in plain.text and not plain.images

    _ok(client.put(f"/businesses/{business_id}", json={"payment_iban": IBAN}, headers=salon["headers"]), "iban")
    message = _reminder(db, business_id, booked["id"])
    assert IBAN in message.text and str(booked["id"]) in message.text and "450.00 CZK" in message.text
    assert len(message.images) == 1
    cid, png = message.images[0]
    assert png[:4] == b"\x89PNG" and f'src="cid:{cid}"' in message.html

    chat = _reminder(db, business_id, booked["id"], channel="telegram")
    assert IBAN in chat.text and not chat.images
