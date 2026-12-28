"""A freed time can be offered by SMS (XT-1228).

Offers live for two hours, so the salon may send them by SMS first - to people who left a phone when they joined.
The link in the SMS is short and really confirms; when the SMS surely did not arrive, the e-mail follows.
"""
# ruff: noqa: F811 - fixtures of the neighbours are imported by name
import base64
from datetime import timedelta

import pytest
from pydantic import SecretStr

from app.api.core import channel_accounts, notification_templates, waitlist_service
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.notification_transport import billed_parts
from app.db.models.business import Business
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.waitlist import WaitlistOffer
from tests.test_waitlist import _join, _ok, salon  # noqa: F401 - fixture

PHONE = "+420777555444"


@pytest.fixture
def by_sms(client, db, salon, monkeypatch):
    monkeypatch.setattr(settings, "channel_account_keys",
                        SecretStr("k1:" + base64.urlsafe_b64encode(b"W" * 32).decode().rstrip("=")))
    monkeypatch.setattr(settings, "channel_chain_delivery_enabled", True)
    monkeypatch.setattr(settings, "frontend_url", "https://xtrix.cz")
    spec = channel_accounts.provider_for("sms", "bulkgate")
    channel_accounts.save(db, salon["business"]["id"], spec, "Linie",
                          {"application_id": "1", "application_token": "t"}).status = "verified"
    db.commit()
    _route(client, salon, "sms")
    return salon


def _route(client, salon, route):
    _ok(client.put("/businesses/me/message-routes", json={"routes": {"waitlist_offer": route}},
                   headers=salon["headers"]), "route")


def _offer(client, db, salon, **person):
    _ok(_join(client, salon, **person), "join")
    waitlist_service.release_slot(db, db.get(Business, salon["business"]["id"]), salon["service"]["id"],
                                  salon["owner"].id, salon["start"])
    return db.query(WaitlistOffer).order_by(WaitlistOffer.id.desc()).first()


def _rows(db, offer):
    db.expire_all()
    return {row.channel: row for row in db.query(NotificationOutbox).filter(
        NotificationOutbox.kind == "waitlist_offer",
        NotificationOutbox.event_key.like(f"waitlist_offer:{offer.id}%"))}


@pytest.mark.parametrize("language", ["cs", "ru"])
def test_the_offer_goes_by_sms_and_its_link_confirms(client, db, by_sms, language):
    offer = _offer(client, db, by_sms, phone=PHONE)
    row = _rows(db, offer)["sms"]
    assert row.recipient == PHONE
    row.language = language
    text = notification_templates.render_outbox_notification(db, row).text
    assert text.startswith("Wait Salon: ") and "10:00" in text
    assert billed_parts(text) == (1 if language == "cs" else 2)
    base, _, token = text.rsplit(" ", 1)[1].partition("#token=")
    assert base == "https://xtrix.cz/waitlist/offer" and len(token) == 16
    accepted = client.post("/public/waitlist/offer/accept", headers={"X-Waitlist-Token": token})
    assert accepted.status_code in (200, 201), accepted.text


def test_without_a_phone_or_the_route_it_stays_an_email(client, db, by_sms):
    assert set(_rows(db, _offer(client, db, by_sms))) == {"email"}


def test_the_default_route_is_an_email_even_with_a_phone(client, db, by_sms):
    _route(client, by_sms, "free")
    assert set(_rows(db, _offer(client, db, by_sms, phone=PHONE))) == {"email"}


def test_an_undelivered_sms_is_followed_by_the_email_while_the_offer_is_open(client, db, by_sms):
    offer = _offer(client, db, by_sms, phone=PHONE)
    row = _rows(db, offer)["sms"]
    row.status, row.sent_at = "sent", utcnow() - timedelta(hours=1)
    db.commit()
    # no report is not a refusal: a second message would break the link in the first one
    assert waitlist_service.email_unreached_offers(db, utcnow()) == 0
    row.delivery_status = "undelivered"
    db.commit()
    assert waitlist_service.email_unreached_offers(db, offer.expires_at + timedelta(minutes=1)) == 0
    assert waitlist_service.email_unreached_offers(db, utcnow()) == 1
    db.commit()
    assert waitlist_service.email_unreached_offers(db, utcnow()) == 0
    assert _rows(db, offer)["email"].recipient == "wait.guest@example.com"


def test_an_offer_that_closed_takes_its_sms_back(client, db, by_sms):
    offer = _offer(client, db, by_sms, phone=PHONE)
    waitlist_service.expire_offer(db, db.get(WaitlistOffer, offer.id))
    assert _rows(db, offer)["sms"].status == "cancelled"


def test_off_makes_no_offers(client, db, by_sms):
    _route(client, by_sms, "off")
    assert _offer(client, db, by_sms, phone=PHONE) is None
