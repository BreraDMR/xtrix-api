"""PILOT_SMS_DELIVERY_ENABLED lets SMS out of the pilot, and nothing else (XT-1231).

The pilot closes every channel; e-mail and SMS each have a switch of their own. WhatsApp, Telegram and phone pushes
stay closed whatever the switches say, and the salon's own accounts obey the same rule as the platform's.
"""
# ruff: noqa: F811 - fixtures of the neighbours are imported by name
import pytest

from app.api.core import channel_accounts, channel_chain
from app.api.core.config import Settings, settings
from app.api.core.notification_transport import OutboundMessage, get_notification_transport
from app.db.models.business_channel_account import BusinessChannelAccount
from tests.test_channel_chain import SMS, WHATSAPP, _account, _chain, live, salon  # noqa: F401 - fixtures

PHONE = "+420777555444"


@pytest.fixture
def pilot(live, salon, client, db, monkeypatch):
    _account(client, db, salon, SMS)
    _account(client, db, salon, WHATSAPP)
    _chain(client, salon, ["whatsapp", "sms"])
    monkeypatch.setattr(settings, "pilot_mode_enabled", True)
    monkeypatch.setattr(settings, "pilot_email_delivery_enabled", True)
    monkeypatch.setattr(settings, "pilot_sms_delivery_enabled", True, raising=False)
    return salon["business_id"]


def test_the_switch_is_off_by_default():
    assert Settings.model_fields["pilot_sms_delivery_enabled"].default is False


def test_only_sms_leaves_the_pilot(db, pilot):
    assert channel_accounts.salon_transport(db, pilot, "sms") is not None
    for channel in ("whatsapp", "telegram", "instagram", "tg_business"):
        assert channel_accounts.salon_transport(db, pilot, channel) is None, channel
    for channel in ("whatsapp", "telegram", "push"):
        result = get_notification_transport().send(OutboundMessage(channel=channel, recipient=PHONE, text="Hi"))
        assert (result.status, result.error) == ("skipped", "pilot_delivery_disabled"), channel


def test_without_the_switch_the_pilot_keeps_sms_too(db, pilot, monkeypatch):
    monkeypatch.setattr(settings, "pilot_sms_delivery_enabled", False)
    assert channel_accounts.salon_transport(db, pilot, "sms") is None
    result = get_notification_transport().send(OutboundMessage(channel="sms", recipient=PHONE, text="Hi"))
    assert result.error == "pilot_delivery_disabled"


def test_the_sms_switch_alone_does_not_open_email(db, pilot, live, monkeypatch):
    monkeypatch.setattr(settings, "pilot_email_delivery_enabled", False)
    result = get_notification_transport().send(
        OutboundMessage(channel="email", recipient="jana@seznam.cz", subject="Hi", text="Hi"))
    assert (result.status, result.error) == ("skipped", "pilot_delivery_disabled")
    assert channel_accounts.salon_transport(db, pilot, "email") is None
    assert channel_accounts.salon_transport(db, pilot, "sms") is not None


def test_the_chain_offers_sms_only(db, pilot, monkeypatch):
    assert channel_chain.active(db, pilot, "booking_reminder") == ["sms"]
    monkeypatch.setattr(settings, "channel_chain_delivery_enabled", False)
    assert channel_chain.active(db, pilot, "booking_reminder") == []
    monkeypatch.setattr(settings, "channel_chain_delivery_enabled", True)
    monkeypatch.setattr(settings, "pilot_sms_delivery_enabled", False)
    assert channel_chain.active(db, pilot, "booking_reminder") == []


def test_the_owner_can_test_the_sms_account_in_the_pilot(client, db, pilot, salon, live):
    ids = {row.channel: row.id for row in db.query(BusinessChannelAccount)}
    sms = client.post(f"/channels/accounts/{ids['sms']}/test", headers=salon["headers"]).json()
    assert sms["result"] == "sent"
    whatsapp = client.post(f"/channels/accounts/{ids['whatsapp']}/test", headers=salon["headers"]).json()
    assert (whatsapp["result"], whatsapp["error"]) == ("skipped", "pilot_delivery_disabled")
    assert len(live) == 1
