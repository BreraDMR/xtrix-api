"""A published salon whose subscription ran out: the card says so and keeps the salon's contacts."""
from datetime import timedelta

import pytest

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.crud import crud_subscription
from app.db.models.business import Business
from app.db.models.public_booking import PublicBookingSettings
from tests.tenant_world import build_tenant


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.setattr(settings, "pilot_mode_enabled", True, raising=False)


def _expire(db, user, days):
    sub = crud_subscription.get_active_subscription(db, user.id)
    sub.trial_end = utcnow() - timedelta(days=days)
    sub.current_period_end = sub.trial_end
    db.commit()


def _publish(db, tenant, slug, *, enabled=True):
    business = db.get(Business, tenant["business"]["id"])
    business.address = "Vinohradská 1, Praha"
    business.phone = "+420700000001"
    business.email = "salon@example.com"
    db.add(PublicBookingSettings(business_id=business.id, slug=slug, is_enabled=enabled))
    db.commit()


def test_paused_salon_card_keeps_the_public_contacts(client, db, make_user, headers_for, pilot):
    tenant = build_tenant(client, make_user, headers_for, "Paused", "+42071301")
    _publish(db, tenant, "paused-salon")
    _expire(db, tenant["owner"], 4)

    response = client.get("/public/booking/paused-salon")
    assert response.status_code == 402, response.text
    detail = response.json()["error"]["detail"]
    assert detail["code"] == "subscription_required"
    assert detail["salon"] == {
        "name": "Paused Salon", "address": "Vinohradská 1, Praha",
        "phone": "+420700000001", "email": "salon@example.com",
    }
    # the rest of the public routes stay closed and say nothing more
    services = client.get("/public/booking/paused-salon/services")
    assert services.status_code == 402
    assert "salon" not in (services.json()["error"].get("detail") or {})


def test_unknown_or_switched_off_links_still_reveal_nothing(client, db, make_user, headers_for, pilot):
    tenant = build_tenant(client, make_user, headers_for, "Hidden", "+42071302")
    _publish(db, tenant, "hidden-salon", enabled=False)
    _expire(db, tenant["owner"], 4)

    for slug in ("hidden-salon", "no-such-salon"):
        response = client.get(f"/public/booking/{slug}")
        assert response.status_code == 404, response.text
        assert "+420700000001" not in response.text
        assert "Hidden Salon" not in response.text
