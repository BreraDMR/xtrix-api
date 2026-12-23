"""Instagram Direct through the salon's own Meta app (C12, decision 23.12): webhook, inbox, answers.

Until Xtrix has its own Meta app (C0) a salon plugs in its own one, the way it plugs in its own Twilio: the
Instagram account id is the sender, the keys are the account's access token and the app secret. Meta checks the
webhook address with a GET (hub.verify_token, answered with hub.challenge) and signs every POST with
X-Hub-Signature-256 made with the app secret. Instagram lets a business answer only within 24 hours of the
client's last message and never write first. Meta is never called for real here.
"""
import base64
import hashlib
import hmac
import json

import pytest
import requests
from pydantic import SecretStr

from app.api.core import notification_transport
from app.api.core.config import settings
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.conversation import Conversation, ConversationMessage

KEY = "k1:" + base64.urlsafe_b64encode(b"I" * 32).decode().rstrip("=")
PUBLIC = "https://api.xtrix.example"
IG_ID = "17841400000000001"
SECRET = "meta-app-secret"
TOKEN = "IGAA-salon-token"
ACCOUNT = {"channel": "instagram", "provider": "meta_instagram", "sender": IG_ID,
           "credentials": {"access_token": TOKEN, "app_secret": SECRET}}
CLIENT_IGSID = "5550001112223334"


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code, self.body, self.text = status_code, body, ""

    def json(self):
        return self.body


@pytest.fixture
def meta(monkeypatch):
    calls = {"post": [], "get": [], "me": IG_ID}

    def post(url, json=None, headers=None, timeout=None, **kwargs):
        calls["post"].append((url, json, headers))
        return FakeResponse(200, {"recipient_id": CLIENT_IGSID, "message_id": "mid.out1"})

    def get(url, params=None, headers=None, timeout=None, **kwargs):
        calls["get"].append((url, params, headers))
        return FakeResponse(200, {"user_id": calls["me"], "username": "salon.linie"})
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(requests, "get", get)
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
    return client.get("/channels/accounts", headers=owner["headers"]).json()["accounts"][0]


def _event(text="Dobrý den, máte volno v sobotu?", sender=CLIENT_IGSID, recipient=IG_ID, echo=False):
    message = {"mid": "mid.in1", "text": text, **({"is_echo": True} if echo else {})}
    return {"object": "instagram", "entry": [{"id": IG_ID, "time": 1766400000, "messaging": [
        {"sender": {"id": sender}, "recipient": {"id": recipient}, "timestamp": 1766400000, "message": message}]}]}


def _post(client, url, payload, secret=SECRET, signature=None):
    body = json.dumps(payload).encode()
    if signature is None:
        signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(url.removeprefix(PUBLIC), content=body,
                       headers={"Content-Type": "application/json", "X-Hub-Signature-256": signature})


def test_instagram_is_offered_and_its_rules_are_known(client, owner):
    providers = client.get("/channels/providers", headers=owner["headers"]).json()
    instagram = next(p for p in providers if p["channel"] == "instagram")
    assert instagram["provider"] == "meta_instagram"
    assert instagram["credential_fields"] == ["access_token", "app_secret"]
    assert instagram["capabilities"]["can_start_conversation"] is False
    assert instagram["capabilities"]["reply_window_hours"] == 24
    bad = {**ACCOUNT, "sender": "@salon.linie"}
    assert client.put("/channels/accounts", json=bad, headers=owner["headers"]).status_code == 422


def test_the_card_shows_the_webhook_and_meta_can_check_it(client, meta, owner):
    account = _account(client, owner)
    url, verify = account["delivery_report_url"], account["webhook_verify_token"]
    assert url.startswith(f"{PUBLIC}/public/instagram/{account['id']}/") and verify
    path = url.removeprefix(PUBLIC)
    ok = client.get(path, params={"hub.mode": "subscribe", "hub.verify_token": verify, "hub.challenge": "1158201444"})
    assert ok.status_code == 200 and ok.text == "1158201444"
    wrong = client.get(path, params={"hub.mode": "subscribe", "hub.verify_token": "guess", "hub.challenge": "1"})
    assert wrong.status_code == 403


def test_a_direct_message_lands_in_the_inbox(client, db, meta, owner):
    account = _account(client, owner)
    response = _post(client, account["delivery_report_url"], _event())
    assert response.status_code == 200
    business_id = db.get(BusinessChannelAccount, account["id"]).business_id
    conversation = db.query(Conversation).filter_by(business_id=business_id, channel="instagram").one()
    assert conversation.external_chat_id == CLIENT_IGSID and conversation.unread == 1
    message = db.query(ConversationMessage).filter_by(conversation_id=conversation.id).one()
    assert message.direction == "in" and message.text == "Dobrý den, máte volno v sobotu?"


def test_forged_echoed_or_foreign_events_get_nothing(client, db, meta, owner):
    account = _account(client, owner)
    url = account["delivery_report_url"]
    assert _post(client, url, _event(), signature="sha256=bogus").status_code == 403
    assert _post(client, url, _event(), secret="other").status_code == 403
    assert _post(client, f"{PUBLIC}/public/instagram/{account['id']}/wrong", _event()).status_code == 404
    # signed right, but the salon's own answer coming back, or meant for another account: ignored
    assert _post(client, url, _event(sender=IG_ID, recipient=CLIENT_IGSID, echo=True)).status_code == 200
    assert _post(client, url, _event(recipient="17841400000000999")).status_code == 200
    assert db.query(Conversation).count() == 0


def test_the_test_button_checks_the_account_with_meta(client, db, meta, owner):
    account = _account(client, owner)
    meta["me"] = "17841400000000999"
    r = client.post(f"/channels/accounts/{account['id']}/test", headers=owner["headers"])
    assert r.json()["result"] == "failed" and r.json()["error"] == "instagram_account_mismatch"
    meta["me"] = IG_ID
    r = client.post(f"/channels/accounts/{account['id']}/test", headers=owner["headers"])
    assert r.json()["result"] == "sent" and r.json()["account"]["status"] == "verified"
    url, _params, headers = meta["get"][-1]
    assert url.startswith("https://graph.instagram.com/") and headers["Authorization"] == f"Bearer {TOKEN}"
    assert meta["post"] == []  # nothing is written to anyone for the check


def _verified(client, owner):
    account = _account(client, owner)
    r = client.post(f"/channels/accounts/{account['id']}/test", headers=owner["headers"])
    assert r.json()["account"]["status"] == "verified"
    return account


def test_an_answer_within_a_day_leaves_through_the_salons_account(client, db, meta, owner):
    account = _verified(client, owner)
    _post(client, account["delivery_report_url"], _event())
    conversation_id = client.get("/inbox/conversations", headers=owner["headers"]).json()[0]["id"]
    answer = client.post(f"/inbox/conversations/{conversation_id}/messages", headers=owner["headers"],
                         json={"text": "Ano, v 10:00 je volno."}).json()
    assert answer["direction"] == "out" and answer["status"] == "sent"
    url, body, headers = meta["post"][-1]
    assert url == f"https://graph.instagram.com/v21.0/{IG_ID}/messages"
    assert body == {"recipient": {"id": CLIENT_IGSID}, "message": {"text": "Ano, v 10:00 je volno."}}
    assert headers["Authorization"] == f"Bearer {TOKEN}"


def test_after_a_day_instagram_is_not_called(client, db, meta, owner):
    from datetime import timedelta
    account = _verified(client, owner)
    _post(client, account["delivery_report_url"], _event())
    db.query(ConversationMessage).update({ConversationMessage.created_at: ConversationMessage.created_at - timedelta(hours=25)})
    db.commit()
    conversation_id = client.get("/inbox/conversations", headers=owner["headers"]).json()[0]["id"]
    answer = client.post(f"/inbox/conversations/{conversation_id}/messages", headers=owner["headers"],
                         json={"text": "Omlouváme se za zpoždění."}).json()
    assert answer["status"] == "skipped" and answer["error"] == "instagram_window_closed"
    assert meta["post"] == []
