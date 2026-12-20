"""WhatsApp templates through Twilio (C6, second slice). WhatsApp lets a business write freely only within 24 hours
of the client's last message; otherwise only an approved template goes. A salon maps its notification kinds to its
approved Twilio templates (ContentSid) and the order of their variables; a notification outside the window goes as
that template, without one it is skipped (the channel chain moves on). Twilio is never called for real here."""
import json
from datetime import timedelta

import pytest

from app.api.core import inbox, notification_templates
from app.api.core.clock import utcnow
from app.api.core.notification_transport import OutboundMessage, TwilioConfig, TwilioTransport
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.conversation import ConversationMessage
from app.db.models.notification_outbox import NotificationOutbox
# salon by import, not only by plugin: the waitlist tests have a salon of their own, and in a full run theirs can win
from tests.test_multi_service import _ok, salon  # noqa: F401 - fixture
from tests.test_twilio_webhooks import ACCOUNT, owner, twilio  # noqa: F401 - fixtures

pytest_plugins = ["tests.test_multi_service"]

SID = "HX" + "0123456789abcdef" * 2
TEMPLATES = {"booking_reminder": {"content_sid": SID, "variables": ["name", "when", "service"]}}
VALUES = {"name": "Jana", "when": "8. 12. 10:00", "service": "Střih", "team": "Linie", "link": "https://x/m"}


def _transport(calls, templates=None):
    return TwilioTransport(TwilioConfig("AC" + "1" * 32, "token", "+420777000111", "whatsapp:+420777000111", "",
                                        TEMPLATES if templates is None else templates), name="salon_twilio")


def _message(window_open, kind="booking_reminder"):
    return OutboundMessage(channel="whatsapp", recipient="+420777555444", text="Připomínka: zítra v 10:00",
                           data={"whatsapp": {"kind": kind, "values": VALUES, "window_open": window_open}})


def test_outside_the_window_the_template_goes_with_its_variables(twilio):  # noqa: F811
    result = _transport(twilio).send(_message(window_open=False))
    assert result.status == "sent"
    sent = twilio[-1][1]
    assert sent["ContentSid"] == SID and "Body" not in sent
    assert json.loads(sent["ContentVariables"]) == {"1": "Jana", "2": "8. 12. 10:00", "3": "Střih"}


def test_inside_the_window_the_text_goes_as_it_is(twilio):  # noqa: F811
    _transport(twilio).send(_message(window_open=True))
    sent = twilio[-1][1]
    assert sent["Body"] == "Připomínka: zítra v 10:00" and "ContentSid" not in sent


def test_without_a_template_the_message_is_skipped(twilio):  # noqa: F811
    result = _transport(twilio).send(_message(window_open=False, kind="booking_cancelled"))
    assert result.status == "skipped" and result.error == "whatsapp_template_missing"
    assert twilio == []


def test_the_platform_account_keeps_sending_text(twilio):  # noqa: F811
    TwilioTransport(TwilioConfig("AC" + "1" * 32, "token", "+420777000111", "whatsapp:+420777000111")).send(
        _message(window_open=False))
    assert twilio[-1][1]["Body"]


def test_the_rendered_reminder_knows_the_window(client, db, salon):  # noqa: F811
    visit = _ok(client.post('/visits/', headers=salon['headers'], json={
        'client_id': salon['client']['id'], 'specialist_id': salon['owner'].id, 'service_id': salon['first']['id'],
        'date_start': (salon['start'] + timedelta(days=1)).isoformat()}), 'visit')
    business_id = salon['business']['id']
    row = NotificationOutbox(business_id=business_id, visit_id=visit['id'], event_key=f"visit:{visit['id']}:reminder:wa",
                             kind="booking_reminder", channel="whatsapp", recipient="+420777555444", language="cz",
                             payload={"client_name": "Jana", "service_name": "Střih", "business_name": "Linie",
                                      "start": visit['date_start'], "business_timezone": "Europe/Prague"}, status="pending")
    db.add(row)
    db.commit()
    closed = notification_templates.render_outbox_notification(db, row).data["whatsapp"]
    assert closed["kind"] == "booking_reminder" and closed["window_open"] is False
    assert closed["values"]["name"] == "Jana" and closed["values"]["service"] == "Střih"
    message = inbox.record_inbound(db, business_id, "whatsapp", "+420777555444", "Ahoj")
    db.commit()
    assert notification_templates.render_outbox_notification(db, row).data["whatsapp"]["window_open"] is True
    message.created_at = utcnow() - timedelta(hours=25)
    db.commit()
    assert notification_templates.render_outbox_notification(db, row).data["whatsapp"]["window_open"] is False
    assert db.query(ConversationMessage).count() == 1


def test_the_owner_maps_kinds_to_templates(client, db, twilio, owner):  # noqa: F811
    r = client.put("/channels/accounts", json=ACCOUNT, headers=owner["headers"])
    account_id = r.json()["id"]
    url = f"/channels/accounts/{account_id}/whatsapp-templates"
    saved = client.put(url, json={"templates": TEMPLATES}, headers=owner["headers"])
    assert saved.status_code == 200, saved.text
    assert saved.json()["whatsapp_templates"] == TEMPLATES
    listed = client.get("/channels/accounts", headers=owner["headers"]).json()["accounts"][0]
    assert listed["whatsapp_templates"] == TEMPLATES
    for bad in ({"booking_reminder": {"content_sid": "nope", "variables": []}},
                {"birthday_party": {"content_sid": SID, "variables": []}},
                {"booking_reminder": {"content_sid": SID, "variables": ["password"]}}):
        assert client.put(url, json={"templates": bad}, headers=owner["headers"]).status_code == 422
    transport = __import__("app.api.core.channel_accounts", fromlist=["x"]).transport_of(
        db.get(BusinessChannelAccount, account_id), "Linie")
    transport.send(_message(window_open=False))
    assert twilio[-1][1]["ContentSid"] == SID


def test_templates_are_only_for_whatsapp_and_the_own_salon(client, db, twilio, owner, make_user, headers_for):  # noqa: F811
    sms = client.put("/channels/accounts", json={**ACCOUNT, "channel": "sms"}, headers=owner["headers"]).json()["id"]
    assert client.put(f"/channels/accounts/{sms}/whatsapp-templates", json={"templates": TEMPLATES},
                      headers=owner["headers"]).status_code == 409
    wa = client.put("/channels/accounts", json=ACCOUNT, headers=owner["headers"]).json()["id"]
    stranger = make_user("business_owner", phone="+420777123999", email="stranger.wa@example.com")
    other = headers_for(stranger)
    client.post("/businesses/", json={"name": "Jiný", "business_type": "salon"}, headers=other)
    assert client.put(f"/channels/accounts/{wa}/whatsapp-templates", json={"templates": TEMPLATES},
                      headers=other).status_code == 404
