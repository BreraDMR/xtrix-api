"""XT-1166: a guest's booking link of a paused salon speaks to the guest, keeps the booking and the salon's contacts."""
import pytest

from app.api.core.booking_manage_access import issue_token
from app.api.core.config import settings
from app.db.models.business import Business
from app.db.models.visit import Visit
from tests.tenant_world import build_tenant
from tests.test_public_booking_paused import _expire

GUEST = "The salon isn't taking online changes right now"


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.setattr(settings, "pilot_mode_enabled", True, raising=False)


def _link(db, tenant):
    business = db.get(Business, tenant["business"]["id"])
    business.address, business.phone, business.email = "Vinohradská 1, Praha", "+420700000001", "salon@example.com"
    db.commit()
    raw, _ = issue_token(db, db.get(Visit, tenant["visit"]["id"]))
    db.commit()
    return {"X-Booking-Token": raw, "Accept-Language": "en"}


def test_a_blocked_salon_still_shows_the_booking_and_the_contacts(client, db, make_user, headers_for, pilot):
    tenant = build_tenant(client, make_user, headers_for, "Blocked", "+42071311")
    headers = _link(db, tenant)
    _expire(db, tenant["owner"], 4)
    response = client.get("/public/booking-management", headers=headers)
    assert response.status_code == 402, response.text
    error = response.json()["error"]
    assert GUEST in error["message"] and "subscription" not in error["message"].lower()
    assert error["detail"]["salon"] == {"name": "Blocked Salon", "address": "Vinohradská 1, Praha",
                                        "phone": "+420700000001", "email": "salon@example.com"}
    booking = error["detail"]["booking"]
    assert booking["booking_id"] == tenant["visit"]["id"] and booking["service_name"] and booking["start"]


def test_a_read_only_salon_shows_the_booking_without_online_changes(client, db, make_user, headers_for, pilot):
    tenant = build_tenant(client, make_user, headers_for, "Reading", "+42071312")
    headers = _link(db, tenant)
    _expire(db, tenant["owner"], 1)
    response = client.get("/public/booking-management", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["changes_available"] is False
    cancel = client.post("/public/booking-management/cancel", headers=headers)
    assert cancel.status_code == 402, cancel.text
    assert GUEST in cancel.json()["error"]["message"]


def test_an_open_salon_takes_online_changes(client, db, make_user, headers_for, pilot):
    tenant = build_tenant(client, make_user, headers_for, "Open", "+42071313")
    response = client.get("/public/booking-management", headers=_link(db, tenant))
    assert response.status_code == 200, response.text
    assert response.json()["changes_available"] is True
