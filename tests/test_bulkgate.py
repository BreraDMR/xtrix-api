"""SMS through the salon's own BulkGate account (C7, first slice).

Decision 22.11: SMS go through BulkGate. A salon plugs in its application id and token; the sender
is its registered name (gText) or its own verified number (gOwn). Only transactional messages go
this way. BulkGate is never called for real here.
"""
import base64

import pytest
import requests
from pydantic import SecretStr

from app.api.core import notification_transport
from app.api.core.config import settings
from app.api.core.notification_transport import OutboundMessage

KEY = "k1:" + base64.urlsafe_b64encode(b"B" * 32).decode().rstrip("=")
URL = "https://portal.bulkgate.com/api/1.0/simple/transactional"
ACCOUNT = {"channel": "sms", "provider": "bulkgate", "sender": "Linie",
           "credentials": {"application_id": "12345", "application_token": "bg-secret-token"}}


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code, self.body = status_code, body

    def json(self):
        return self.body


@pytest.fixture
def bulkgate(monkeypatch):
    calls = []
    answer = {"value": FakeResponse(200, {"data": {"status": "accepted", "sms_id": "tmp1", "number": "420777123456"}})}

    def post(url, json=None, timeout=None, **kwargs):
        calls.append((url, json))
        return answer["value"]

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(KEY))
    monkeypatch.setattr(settings, "notification_transport", "live")
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(notification_transport, "_transport", None)
    yield calls, answer
    monkeypatch.setattr(notification_transport, "_transport", None)


@pytest.fixture
def owner(client, make_user, headers_for):
    user = make_user("business_owner", phone="+420777123456")
    headers = headers_for(user)
    r = client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers)
    assert r.status_code in (200, 201), r.text
    return {"user": user, "headers": headers}


def _save(client, owner, payload=ACCOUNT):
    r = client.put("/channels/accounts", json=payload, headers=owner["headers"])
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_the_owners_test_sms_goes_through_the_salons_bulkgate(client, bulkgate, owner):
    calls, _ = bulkgate
    account_id = _save(client, owner)
    body = client.post(f"/channels/accounts/{account_id}/test", headers=owner["headers"]).json()
    assert body["result"] == "sent" and body["account"]["status"] == "verified"
    url, sent = calls[0]
    assert url == URL
    assert sent["application_id"] == "12345" and sent["application_token"] == "bg-secret-token"
    assert sent["number"] == "420777123456"
    assert (sent["sender_id"], sent["sender_id_value"]) == ("gText", "Linie")
    assert "bg-secret-token" not in str(body)


def test_the_salons_own_number_is_sent_as_gown(bulkgate, monkeypatch):
    calls, _ = bulkgate
    from app.api.core.notification_transport import BulkGateConfig, BulkGateTransport
    transport = BulkGateTransport(BulkGateConfig("1", "t", "+420777000111"))
    result = transport.send(OutboundMessage(channel="sms", recipient="+420777999888", text="Hi"))
    assert result.status == "sent" and result.provider_message_id == "tmp1"
    assert (calls[0][1]["sender_id"], calls[0][1]["sender_id_value"]) == ("gOwn", "420777000111")
    assert calls[0][1]["unicode"] is False


def test_text_outside_the_gsm_alphabet_goes_as_unicode(bulkgate):
    calls, _ = bulkgate
    from app.api.core.notification_transport import BulkGateConfig, BulkGateTransport
    BulkGateTransport(BulkGateConfig("1", "t", "Linie")).send(
        OutboundMessage(channel="sms", recipient="+420777999888", text="Напоминание о визите"))
    # Czech goes in 7 bits without its diacritics since W67 (test_sms_plain_latin_w67.py)
    assert calls[0][1]["unicode"] is True


@pytest.mark.parametrize("status,body,expected", [
    (401, {"type": "unknown_identity", "code": 401, "error": "Unknown identity", "detail": None},
     ("failed", "bulkgate:unknown_identity")),
    # a wrong number never gets right by retrying
    (400, {"type": "invalid_phone_number", "code": 400, "error": "Invalid phone number", "detail": None},
     ("skipped", "bulkgate:invalid_phone_number")),
    (500, {}, ("failed", "bulkgate_http:500")),
])
def test_errors_are_named_after_bulkgate(bulkgate, status, body, expected):
    _, answer = bulkgate
    answer["value"] = FakeResponse(status, body)
    from app.api.core.notification_transport import BulkGateConfig, BulkGateTransport
    result = BulkGateTransport(BulkGateConfig("1", "t", "Linie")).send(
        OutboundMessage(channel="sms", recipient="+420777999888", text="Hi"))
    assert (result.status, result.error) == expected


@pytest.mark.parametrize("sender", ["Linie Beauty Salon", "Li", "Linie!", "+42"])
def test_a_sender_bulkgate_would_refuse_is_rejected(client, bulkgate, owner, sender):
    r = client.put("/channels/accounts", json={**ACCOUNT, "sender": sender}, headers=owner["headers"])
    assert r.status_code == 422, r.text


def test_bulkgate_is_offered_for_sms(client, owner):
    providers = {(p["channel"], p["provider"]): p for p in client.get("/channels/providers", headers=owner["headers"]).json()}
    assert providers[("sms", "bulkgate")]["credential_fields"] == ["application_id", "application_token"]
