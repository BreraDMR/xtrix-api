"""A salon's own channel accounts (C1): its keys for SMTP, Twilio or its Telegram bot.

Keys are encrypted with CHANNEL_ACCOUNT_KEYS and never come back from the API; without a key
on the server nothing is stored, so a key never lands in the database in clear.
"""
import base64

import pytest
from pydantic import SecretStr

from app.api.core import channel_accounts
from app.api.core.config import settings
from app.db.models.business_channel_account import BusinessChannelAccount

KEY_A = "a1:" + base64.urlsafe_b64encode(b"A" * 32).decode().rstrip("=")
KEY_B = "b2:" + base64.urlsafe_b64encode(b"B" * 32).decode().rstrip("=")
SMTP = {"channel": "email", "provider": "smtp", "sender": "hello@linie.example",
        "credentials": {"host": "smtp.linie.example", "port": "587", "username": "hello", "password": "pa55-SECRET"}}


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(KEY_A))


@pytest.fixture
def owner(client, make_user, headers_for):
    user = make_user("business_owner")
    headers = headers_for(user)
    r = client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers)
    assert r.status_code in (200, 201), r.text
    return {"user": user, "headers": headers, "business_id": r.json()["id"]}


def test_the_owner_saves_smtp_keys_and_never_reads_them_back(client, db, keys, owner):
    r = client.put("/channels/accounts", json=SMTP, headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert "pa55-SECRET" not in r.text
    listing = client.get("/channels/accounts", headers=owner["headers"])
    assert listing.status_code == 200
    assert "pa55-SECRET" not in listing.text
    body = listing.json()
    assert body["keys_available"] is True
    assert body["accounts"] == [{"id": r.json()["id"], "channel": "email", "provider": "smtp",
                                 "sender": "hello@linie.example", "status": "unverified",
                                 "credential_fields": ["host", "password", "port", "username"],
                                 "last_error": None, "delivery_report_url": None, "webhook_verify_token": None, "telegram_business": None,
                                 "whatsapp_templates": None}]

    row = db.query(BusinessChannelAccount).one()
    assert row.business_id == owner["business_id"] and row.key_id == "a1"
    assert b"pa55-SECRET" not in bytes(row.ciphertext)
    assert channel_accounts.credentials_of(row) == SMTP["credentials"]


def test_saving_the_same_channel_again_replaces_the_account(client, db, keys, owner):
    client.put("/channels/accounts", json=SMTP, headers=owner["headers"])
    other = {**SMTP, "sender": "info@linie.example",
             "credentials": {**SMTP["credentials"], "password": "new-one"}}
    assert client.put("/channels/accounts", json=other, headers=owner["headers"]).status_code == 200
    row = db.query(BusinessChannelAccount).one()
    db.refresh(row)
    assert row.sender == "info@linie.example"
    assert channel_accounts.credentials_of(row)["password"] == "new-one"


def test_without_a_key_on_the_server_nothing_is_stored(client, db, monkeypatch, owner):
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(""))
    r = client.put("/channels/accounts", json=SMTP, headers=owner["headers"])
    assert r.status_code == 503
    assert db.query(BusinessChannelAccount).count() == 0
    assert client.get("/channels/accounts", headers=owner["headers"]).json() == {"keys_available": False, "accounts": []}


@pytest.mark.parametrize("payload", [
    {**SMTP, "provider": "twilio"},  # twilio does not send email
    {**SMTP, "credentials": {"host": "smtp.linie.example"}},  # missing fields
    {**SMTP, "credentials": {**SMTP["credentials"], "extra": "x"}},  # unknown field
    {**SMTP, "credentials": {**SMTP["credentials"], "password": "x" * 2049}},
    {**SMTP, "sender": "not an address"},
    {"channel": "sms", "provider": "twilio", "sender": "call me",
     "credentials": {"account_sid": "AC1", "auth_token": "t"}},
    {"channel": "telegram", "provider": "telegram_bot", "sender": "linie_bot", "credentials": {}},
])
def test_wrong_keys_for_the_provider_are_rejected(client, db, keys, owner, payload):
    r = client.put("/channels/accounts", json=payload, headers=owner["headers"])
    assert r.status_code == 422, r.text
    assert db.query(BusinessChannelAccount).count() == 0


def test_staff_can_not_see_or_set_the_keys(client, keys, owner, make_user, headers_for, db):
    staff = make_user("specialist")
    staff.business_id = owner["business_id"]
    db.commit()
    assert client.get("/channels/accounts", headers=headers_for(staff)).status_code == 403
    assert client.put("/channels/accounts", json=SMTP, headers=headers_for(staff)).status_code == 403
    assert db.query(BusinessChannelAccount).count() == 0


def test_the_owner_removes_an_account_but_not_someone_elses(client, db, keys, owner, make_user, headers_for):
    account_id = client.put("/channels/accounts", json=SMTP, headers=owner["headers"]).json()["id"]
    stranger = make_user("business_owner")
    sh = headers_for(stranger)
    client.post("/businesses/", json={"name": "Jiny", "business_type": "salon"}, headers=sh)
    assert client.delete(f"/channels/accounts/{account_id}", headers=sh).status_code == 404
    assert db.query(BusinessChannelAccount).count() == 1
    assert client.delete(f"/channels/accounts/{account_id}", headers=owner["headers"]).status_code == 204
    assert db.query(BusinessChannelAccount).count() == 0


def test_a_copied_blob_does_not_open_for_another_salon(client, db, keys, owner, make_user, headers_for):
    client.put("/channels/accounts", json=SMTP, headers=owner["headers"])
    row = db.query(BusinessChannelAccount).one()
    row.business_id = owner["business_id"] + 100_000  # what a blob moved to another salon would look like
    with pytest.raises(channel_accounts.ChannelKeysUnavailable):
        channel_accounts.credentials_of(row)
    db.rollback()


def test_an_older_key_still_opens_accounts_after_rotation(client, db, keys, owner, monkeypatch):
    client.put("/channels/accounts", json=SMTP, headers=owner["headers"])
    monkeypatch.setattr(settings, "channel_account_keys", SecretStr(KEY_B + "," + KEY_A))
    row = db.query(BusinessChannelAccount).one()
    assert channel_accounts.credentials_of(row) == SMTP["credentials"]


def test_twilio_and_telegram_accounts_are_accepted(client, db, keys, owner):
    sms = {"channel": "sms", "provider": "twilio", "sender": "+420777000111",
           "credentials": {"account_sid": "AC123", "auth_token": "tok"}}
    tg = {"channel": "telegram", "provider": "telegram_bot", "sender": "@linie_bot",
          "credentials": {"bot_token": "123:abc"}}
    for payload in (sms, tg):
        r = client.put("/channels/accounts", json=payload, headers=owner["headers"])
        assert r.status_code == 200, r.text
    assert sorted(a["channel"] for a in client.get("/channels/accounts", headers=owner["headers"]).json()["accounts"]) \
        == ["sms", "telegram"]


def test_providers_list_what_each_channel_can_do(client, owner):
    r = client.get("/channels/providers", headers=owner["headers"])
    assert r.status_code == 200
    by_provider = {(p["channel"], p["provider"]): p for p in r.json()}
    assert by_provider[("email", "smtp")]["credential_fields"] == ["host", "port", "username", "password"]
    whatsapp = by_provider[("whatsapp", "twilio")]["capabilities"]
    assert whatsapp["needs_template"] is True and whatsapp["reply_window_hours"] == 24
    telegram = by_provider[("telegram", "telegram_bot")]["capabilities"]
    # a bot can't write to someone who never opened it
    assert telegram["can_start_conversation"] is False
    assert by_provider[("sms", "twilio")]["capabilities"]["max_length"] == 1600
