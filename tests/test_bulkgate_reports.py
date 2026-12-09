"""BulkGate delivery reports and incoming SMS (C7, second slice).

BulkGate calls a GET webhook with no signature, so its address carries a secret made from the
account id with a server key. A report marks the outbox row it belongs to delivered or not;
an incoming SMS (status 10) lands in the salon's inbox.
"""
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.conversation import Conversation, ConversationMessage
from app.db.models.notification_outbox import NotificationOutbox
from tests.test_bulkgate import ACCOUNT, _save, bulkgate, owner  # noqa: F401 - fixtures
from app.api.core.config import settings


def _hook(client, owner, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "public_api_url", "https://api.xtrix.example")
    account_id = _save(client, owner)
    listing = client.get("/channels/accounts", headers=owner["headers"]).json()["accounts"][0]
    url = listing["delivery_report_url"]
    assert url.startswith(f"https://api.xtrix.example/public/bulkgate/{account_id}/")
    return account_id, url.removeprefix("https://api.xtrix.example")


def _sent_row(db, business_id, sms_id="tmp1"):
    row = NotificationOutbox(business_id=business_id, event_key=f"visit:1:reminder:{sms_id}", kind="booking_reminder",
                             channel="sms", recipient="+420777999888", payload={}, status="sent",
                             provider="salon_bulkgate", provider_message_id=sms_id)
    db.add(row)
    db.commit()
    return row


def test_the_report_address_is_shown_only_with_a_public_api(client, bulkgate, owner, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "public_api_url", "")
    _save(client, owner)
    assert client.get("/channels/accounts", headers=owner["headers"]).json()["accounts"][0]["delivery_report_url"] is None


def test_a_delivery_report_marks_the_message(client, db, bulkgate, owner, monkeypatch):  # noqa: F811
    account_id, path = _hook(client, owner, monkeypatch)
    business_id = db.get(BusinessChannelAccount, account_id).business_id
    delivered, lost = _sent_row(db, business_id, "tmp1"), _sent_row(db, business_id, "tmp2")
    assert client.get(path, params={"status": "1", "smsID": "tmp1", "price": "1.2", "channel": "sms"}).status_code == 200
    assert client.get(path, params={"status": "3", "smsID": "tmp2"}).status_code == 200
    db.refresh(delivered)
    db.refresh(lost)
    assert delivered.delivery_status == "delivered" and delivered.delivered_at is not None
    assert lost.delivery_status == "undelivered" and lost.delivered_at is None
    # "queued on the operator's side" is not final and changes nothing
    client.get(path, params={"status": "2", "smsID": "tmp1"})
    db.refresh(delivered)
    assert delivered.delivery_status == "delivered"


def test_a_wrong_secret_gets_nothing(client, db, bulkgate, owner, monkeypatch):  # noqa: F811
    account_id, path = _hook(client, owner, monkeypatch)
    row = _sent_row(db, db.get(BusinessChannelAccount, account_id).business_id)
    assert client.get(f"/public/bulkgate/{account_id}/wrong", params={"status": "1", "smsID": "tmp1"}).status_code == 404
    db.refresh(row)
    assert row.delivery_status is None


def test_a_report_never_touches_another_salons_message(client, db, bulkgate, owner, monkeypatch, make_user, headers_for):  # noqa: F811
    _, path = _hook(client, owner, monkeypatch)
    other = make_user("business_owner")
    business_id = client.post("/businesses/", json={"name": "Jiny", "business_type": "salon"},
                              headers=headers_for(other)).json()["id"]
    theirs = _sent_row(db, business_id, "tmp1")
    client.get(path, params={"status": "1", "smsID": "tmp1"})
    db.refresh(theirs)
    assert theirs.delivery_status is None


def test_an_incoming_sms_lands_in_the_inbox(client, db, bulkgate, owner, monkeypatch):  # noqa: F811
    account_id, path = _hook(client, owner, monkeypatch)
    business_id = db.get(BusinessChannelAccount, account_id).business_id
    person = client.post("/clients/", json={"full_name": "Jana Nova", "contact_phone": "+420777999888"},
                         headers=owner["headers"]).json()
    r = client.get(path, params={"status": "10", "from": "420777999888", "to": "420777000111",
                                 "message": "Can I come later?", "channel": "sms"})
    assert r.status_code == 200
    conversation = db.query(Conversation).filter_by(business_id=business_id).one()
    assert (conversation.channel, conversation.external_chat_id) == ("sms", "+420777999888")
    assert conversation.client_id == person["id"]
    assert db.query(ConversationMessage).one().text == "Can I come later?"
