"""R26: the no-show rule can ask an unreliable client for a deposit when they book online."""
from datetime import timedelta
from decimal import Decimal

from app.db.models.business_audit_event import BusinessAuditEvent
from tests.test_noshow_rule import _no_show, _relation, _rule, _visit
from tests import test_service_payments
from tests.test_service_payments import _attempt, _book, _ok

deposit_salon = test_service_payments.deposit_salon  # the fixture, used by name


def _deposit_off(client, salon):
    _ok(client.put("/businesses/me/public-booking", json={"is_enabled": True, "deposit_type": "none"},
                   headers=salon["headers"]), "deposit off")


def _book_as(client, salon, request_id, email, start=None):
    return client.post(f"/public/booking/{salon['slug']}/bookings", json={
        "service_id": salon["service"]["id"], "staff_id": salon["owner"].id,
        "start": (start or salon["start"]).isoformat() + "Z", "full_name": "Known Guest", "email": email,
        "processing_consent": True, "client_request_id": request_id,
    })


def _known_guest(client, salon, email):
    return _ok(client.post("/clients/", json={"full_name": "Known Guest", "contact_email": email},
                           headers=salon["headers"]), "client")


def test_settings_are_off_by_default_and_checked(client, deposit_salon):
    salon = deposit_salon
    business = salon["business"]
    assert business["noshow_rule_require_deposit"] is False
    assert business["noshow_rule_deposit_percent"] == 50
    saved = _rule(client, salon, noshow_rule_require_deposit=True, noshow_rule_deposit_percent=100)
    assert saved["noshow_rule_require_deposit"] is True and saved["noshow_rule_deposit_percent"] == 100
    for bad in ({"noshow_rule_deposit_percent": 0}, {"noshow_rule_deposit_percent": 101},
                {"noshow_rule_require_deposit": None}):
        response = client.put(f"/businesses/{business['id']}", json=bad, headers=salon["headers"])
        assert response.status_code == 422, (bad, response.text)


def test_reached_rule_asks_for_a_deposit_even_when_the_salon_has_none(client, db, deposit_salon):
    salon = deposit_salon
    _deposit_off(client, salon)
    _rule(client, salon, noshow_rule_enabled=True, noshow_rule_threshold=1,
          noshow_rule_require_deposit=True, noshow_rule_deposit_percent=50)
    guest = _known_guest(client, salon, "unreliable@example.com")
    missed = _visit(client, salon, guest["id"], -5)
    _no_show(client, salon, missed["id"])
    relation = _relation(db, salon, guest["id"])
    assert relation.deposit_required_at is not None and relation.online_booking_blocked_at is None
    applied = db.query(BusinessAuditEvent).filter(BusinessAuditEvent.action == "client.no_show_rule_applied").one()
    assert applied.changes["deposit_required"] is True

    # someone else books as before, without paying
    other = _ok(_book(client, salon, request_id="reliable"), "reliable booking")
    assert other.get("payment") is None

    # the unreliable guest pays half of 20.10 up front
    booking = _ok(_book(client, salon, start=salon["start"] + timedelta(hours=1), request_id="unreliable"), "booking")
    assert booking["payment"] is not None
    assert _attempt(db, booking).amount == Decimal("10.05")

    profile = _ok(client.get(f"/clients/{guest['id']}/profile", headers=salon["headers"]), "profile")
    assert profile["deposit_required"] is True and profile["deposit_required_at"]

    # an undone no-show lifts the requirement
    _ok(client.put(f"/visits/{missed['id']}", json={"status": "completed", "payment_method": "cash"},
                   headers=salon["headers"]), "undo")
    assert _relation(db, salon, guest["id"]).deposit_required_at is None


def test_salon_deposit_stays_when_it_is_larger_and_staff_can_forgive(client, db, deposit_salon):
    salon = deposit_salon  # the salon asks a fixed 12.30 from everyone
    _rule(client, salon, noshow_rule_enabled=True, noshow_rule_threshold=1,
          noshow_rule_require_deposit=True, noshow_rule_deposit_percent=10)
    guest = _known_guest(client, salon, "forgiven@example.com")
    _no_show(client, salon, _visit(client, salon, guest["id"], -5)["id"])
    booking = _ok(_book(client, salon, request_id="forgiven"), "booking")
    assert _attempt(db, booking).amount == Decimal("12.30")

    _deposit_off(client, salon)
    forgiven = _ok(client.put(f"/clients/{guest['id']}/profile", json={"deposit_required": False},
                              headers=salon["headers"]), "forgive")
    assert forgiven["deposit_required"] is False
    assert _relation(db, salon, guest["id"]).deposit_required_at is None
    actions = [row.action for row in db.query(BusinessAuditEvent).filter(
        BusinessAuditEvent.entity_type == "client").order_by(BusinessAuditEvent.id)]
    assert actions[-1] == "client.deposit_unrequired"
    again = _ok(_book_as(client, salon, "forgiven-2", "forgiven@example.com", salon["start"] + timedelta(hours=1)), "again")
    assert again.get("payment") is None

    # staff can ask for it by hand too
    _ok(client.put(f"/clients/{guest['id']}/profile", json={"deposit_required": True},
                   headers=salon["headers"]), "require")
    assert _relation(db, salon, guest["id"]).deposit_required_at is not None


def test_rule_without_the_deposit_switch_changes_nothing(client, db, deposit_salon):
    salon = deposit_salon
    _deposit_off(client, salon)
    _rule(client, salon, noshow_rule_enabled=True, noshow_rule_threshold=1)
    guest = _known_guest(client, salon, "plain@example.com")
    _no_show(client, salon, _visit(client, salon, guest["id"], -5)["id"])
    assert _relation(db, salon, guest["id"]).deposit_required_at is None
    booking = _ok(_book_as(client, salon, "plain-guest", "plain@example.com"), "booking")
    assert booking.get("payment") is None


def test_switching_the_rule_off_stops_asking(client, db, deposit_salon):
    salon = deposit_salon
    _deposit_off(client, salon)
    _rule(client, salon, noshow_rule_enabled=True, noshow_rule_threshold=1, noshow_rule_require_deposit=True)
    guest = _known_guest(client, salon, "later@example.com")
    _no_show(client, salon, _visit(client, salon, guest["id"], -5)["id"])
    _rule(client, salon, noshow_rule_require_deposit=False)
    booking = _ok(_book_as(client, salon, "later-guest", "later@example.com"), "booking")
    assert booking.get("payment") is None
