"""Visitor portal: the client's own certificates and visit packages of one salon."""
import secrets
from datetime import timedelta
from decimal import Decimal

from app.api.core.clock import utcnow
from app.api.core.gift_service import code_digest, token_digest
from app.db.models.gift import GiftCertificate, GiftLedgerEntry, GiftOffer, GiftOrder
from tests.test_client_portal import SHARED_EMAIL, _login, _ok, _portal_headers, _salon

URL = "/public/client-portal/certificates"


def _certificate(db, salon, *, kind="money", buyer_email="someone@example.com",
                 recipient_email=None, spent=Decimal("0"), used_visits=0, expires_in_days=30,
                 name="Gift"):
    business_id = salon["business"]["id"]
    now = utcnow()
    offer = GiftOffer(
        business_id=business_id, name=name, kind=kind, price=Decimal("100"), currency="CZK",
        face_value=Decimal("100") if kind == "money" else None,
        visits_count=5 if kind == "package" else None, validity_days=30,
    )
    db.add(offer)
    db.flush()
    order = GiftOrder(
        business_id=business_id, offer_id=offer.id, provider="sandbox", merchant="m",
        request_key=secrets.token_hex(8), request_hash="h", public_ref=secrets.token_hex(8),
        public_token_hash=token_digest(secrets.token_hex(8)), status="paid",
        offer_snapshot={}, amount=Decimal("100"), currency="CZK", buyer_name="Buyer",
        buyer_email=buyer_email, recipient_email=recipient_email,
        expires_at=now + timedelta(hours=1), paid_at=now,
    )
    db.add(order)
    db.flush()
    code = secrets.token_hex(6).upper()
    certificate = GiftCertificate(
        business_id=business_id, offer_id=offer.id, order_id=order.id, code=code,
        code_hash=code_digest(code), code_last4=code[-4:], kind=kind, status="active",
        issuer_name=salon["business"]["name"], offer_name=name, currency="CZK",
        face_value=Decimal("100") if kind == "money" else Decimal("0"),
        visits_total=5 if kind == "package" else 0,
        recipient_name="Guest", recipient_email=recipient_email,
        buyer_name="Buyer", buyer_email=buyer_email,
        issued_at=now - timedelta(days=1), expires_at=now + timedelta(days=expires_in_days),
    )
    db.add(certificate)
    db.flush()
    db.add(GiftLedgerEntry(
        certificate_id=certificate.id, business_id=business_id, entry_type="issued",
        amount_delta=certificate.face_value, units_delta=certificate.visits_total,
        request_key=f"issue:{order.id}", reason="purchase paid",
    ))
    if spent or used_visits:
        db.add(GiftLedgerEntry(
            certificate_id=certificate.id, business_id=business_id, entry_type="redeemed",
            amount_delta=-spent, units_delta=-used_visits,
            request_key=f"redeem:{order.id}", reason="visit",
        ))
    db.commit()
    return certificate


def test_portal_lists_own_certificates_with_balance_and_no_full_code(client, db, make_user, headers_for):
    alpha = _salon(client, db, make_user, headers_for, "Alpha")
    beta = _salon(client, db, make_user, headers_for, "Beta")
    received = _certificate(db, alpha, recipient_email=SHARED_EMAIL.upper(), spent=Decimal("40"),
                            name="Received")
    bought = _certificate(db, alpha, kind="package", buyer_email=SHARED_EMAIL, used_visits=2,
                          name="Bought")
    _certificate(db, alpha, name="Stranger")
    _certificate(db, beta, recipient_email=SHARED_EMAIL, name="Other salon")

    token, _, _ = _login(client, db, alpha)
    items = _ok(client.get(URL, headers=_portal_headers(token)), "certificates")["items"]

    by_name = {item["offer_name"]: item for item in items}
    assert set(by_name) == {"Received", "Bought"}
    money = by_name["Received"]
    assert money["kind"] == "money"
    assert money["money_balance"] == 60.0
    assert money["currency"] == "CZK"
    assert money["status"] == "active"
    assert money["code_last4"] == received.code_last4
    assert money["role"] == "recipient"
    package = by_name["Bought"]
    assert package["visits_remaining"] == 3
    assert package["visits_total"] == 5
    assert package["role"] == "buyer"
    for item in items:
        assert "code" not in item
        assert "buyer_email" not in item and "recipient_email" not in item
    assert bought.code not in str(items) and received.code not in str(items)


def test_expired_certificate_shows_as_expired_without_balance(client, db, make_user, headers_for):
    alpha = _salon(client, db, make_user, headers_for, "Alpha")
    _certificate(db, alpha, recipient_email=SHARED_EMAIL, expires_in_days=-1, name="Old")
    token, _, _ = _login(client, db, alpha)
    items = _ok(client.get(URL, headers=_portal_headers(token)), "certificates")["items"]
    assert len(items) == 1
    assert items[0]["status"] == "expired"
    assert items[0]["money_balance"] == 0.0


def test_certificates_need_a_portal_session(client):
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers=_portal_headers("nope")).status_code == 401
