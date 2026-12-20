"""WhatsApp through the salon's own Twilio account (C6, decision 06.12): Twilio's webhook.

Twilio POSTs incoming messages and status callbacks to the address shown in the salon's channel card. The address
carries a secret (like BulkGate's) to find the account, and every request must carry Twilio's signature made with
the salon's auth token over that exact address and the posted fields. Incoming WhatsApp lands in the inbox (C5);
a status callback marks the outbox row. Twilio is never called for real here.
"""
import base64
import hashlib
import hmac

import pytest
import requests
from pydantic import SecretStr

from app.api.core import notification_transport
from app.api.core.config import settings
from app.api.core.notification_transport import OutboundMessage
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.conversation import Conversation, ConversationMessage
from app.db.models.notification_outbox import NotificationOutbox

KEY = "k1:" + base64.urlsafe_b64encode(b"T" * 32).decode().rstrip("=")
PUBLIC = "https://api.xtrix.example"
TOKEN = "twilio-auth-token"
SID = "AC" + "1" * 32
ACCOUNT = {"channel": "whatsapp", "provider": "twilio", "sender": "+420777000111",
           "credentials": {"account_sid": SID, "auth_token": TOKEN}}


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code, self.body, self.text = status_code, body, ""

    def json(self):
        return self.body


@pytest.fixture
def twilio(monkeypatch):
    calls = []

    def post(url, data=None, auth=None, timeout=None, **kwargs):
        calls.append((url, data))
        return FakeResponse(201, {"sid": "SM" + "a" * 32})
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(KEY))
    monkeypatch.setattr(settings, "notification_transport", "live")
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "public_api_url", PUBLIC)
    monkeypatch.setattr(notification_transport, "_transport", None)
    yield calls
    monkeypatch.setattr(notification_transport, "_transport", None)


@pytest.fixture
def owner(client, make_user, headers_for):
    user = make_user("business_owner", phone="+420777123456")
    headers = headers_for(user)
    r = client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers)
    assert r.status_code in (200, 201), r.text
    return {"user": user, "headers": headers}


def _account(client, owner):
    r = client.put("/channels/accounts", json=ACCOUNT, headers=owner["headers"])
    assert r.status_code == 200, r.text
    row = client.get("/channels/accounts", headers=owner["headers"]).json()["accounts"][0]
    return row["id"], row["delivery_report_url"]


def _signature(url, fields, token=TOKEN):
    payload = url + "".join(f"{key}{fields[key]}" for key in sorted(fields))
    return base64.b64encode(hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()).decode()


def _post(client, url, fields, signature=None):
    return client.post(url.removeprefix(PUBLIC), data=fields,
                       headers={"X-Twilio-Signature": signature if signature is not None else _signature(url, fields)})


def _incoming(body="Dobrý den, mám zájem o termín", sender="+420777555444"):
    return {"AccountSid": SID, "MessageSid": "SM" + "b" * 32, "From": f"whatsapp:{sender}",
            "To": "whatsapp:+420777000111", "Body": body, "NumMedia": "0", "SmsStatus": "received"}


def test_the_webhook_address_is_shown_on_the_card(client, twilio, owner):
    account_id, url = _account(client, owner)
    assert url.startswith(f"{PUBLIC}/public/twilio/{account_id}/")


def test_an_incoming_whatsapp_lands_in_the_inbox(client, db, twilio, owner):
    account_id, url = _account(client, owner)
    response = _post(client, url, _incoming())
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/xml")
    business_id = db.get(BusinessChannelAccount, account_id).business_id
    conversation = db.query(Conversation).filter_by(business_id=business_id, channel="whatsapp").one()
    assert conversation.external_chat_id == "+420777555444" and conversation.unread == 1
    message = db.query(ConversationMessage).filter_by(conversation_id=conversation.id).one()
    assert message.direction == "in" and message.text == "Dobrý den, mám zájem o termín"


def test_a_forged_or_misaddressed_request_gets_nothing(client, db, twilio, owner):
    account_id, url = _account(client, owner)
    assert _post(client, url, _incoming(), signature="bogus").status_code == 403
    assert _post(client, url, _incoming(), signature=_signature(url, _incoming(), token="other")).status_code == 403
    wrong = f"{PUBLIC}/public/twilio/{account_id}/wrong"
    assert _post(client, wrong, _incoming()).status_code == 404
    other_account = {**_incoming(), "AccountSid": "AC" + "2" * 32}
    assert _post(client, url, other_account).status_code == 200  # signed right, but not this account's: ignored
    assert db.query(Conversation).count() == 0


def test_a_status_callback_marks_the_sent_message(client, db, twilio, owner):
    account_id, url = _account(client, owner)
    business_id = db.get(BusinessChannelAccount, account_id).business_id
    rows = {}
    for sid in ("SMdelivered", "SMfailed", "SMqueued"):
        rows[sid] = NotificationOutbox(business_id=business_id, event_key=f"visit:1:reminder:{sid}", kind="booking_reminder",
                                       channel="whatsapp", recipient="+420777999888", payload={}, status="sent",
                                       provider="salon_twilio", provider_message_id=sid)
        db.add(rows[sid])
    db.commit()
    for sid, status in (("SMdelivered", "read"), ("SMfailed", "undelivered"), ("SMqueued", "sent")):
        fields = {"AccountSid": SID, "MessageSid": sid, "MessageStatus": status, "To": "whatsapp:+420777999888"}
        assert _post(client, url, fields).status_code == 200
    for row in rows.values():
        db.refresh(row)
    assert rows["SMdelivered"].delivery_status == "delivered" and rows["SMdelivered"].delivered_at is not None
    assert rows["SMfailed"].delivery_status == "undelivered"
    assert rows["SMqueued"].delivery_status is None  # not final


def test_a_salon_message_asks_twilio_for_status_callbacks(client, db, twilio, owner):
    from app.api.core import channel_accounts
    account_id, url = _account(client, owner)
    row = db.get(BusinessChannelAccount, account_id)
    transport = channel_accounts.transport_of(row, "Linie")
    result = transport.send(OutboundMessage(channel="whatsapp", recipient="+420777555444", text="Připomínka"))
    assert result.status == "sent"
    sent = twilio[-1][1]
    assert sent["From"] == "whatsapp:+420777000111" and sent["To"] == "whatsapp:+420777555444"
    assert sent["StatusCallback"] == url
