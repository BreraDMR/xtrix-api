"""C5: staff who may edit clients read and answer the inbox (Damir, 06.12).

They see leads and the conversations of clients they have access to; the AI mode stays the owner's.
A role that hides contacts hides a phone number standing in for a lead's name too.
"""
import pytest

from app.api.core import inbox
from app.db.models.user import User


def _ok(r):
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


@pytest.fixture
def salon(client, db, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Inbox Salon", "business_type": "salon"}, headers=h))
    mine = _ok(client.post("/clients/", json={"full_name": "Mine Client", "contact_phone": "+420777100100"},
                           headers=h))
    other = _ok(client.post("/clients/", json={"full_name": "Other Client", "contact_phone": "+420777200200"},
                            headers=h))
    return {"h": h, "business_id": business["id"], "mine": mine, "other": other}


def _staff(client, db, salon, headers_for, email, permissions):
    body = _ok(client.post("/employees/create-with-user", json={"full_name": email.split("@")[0], "email": email,
                                                                "permissions": permissions}, headers=salon["h"]))
    user = db.query(User).filter(User.email == email).one()
    return body.get("employee", body), headers_for(user)


def _write(db, salon, chat, text, *, client_id=None, title="", channel="sms"):
    inbox.record_inbound(db, salon["business_id"], channel, chat, text, title=title, client_id=client_id)
    db.commit()


def _feed(client, headers):
    return {row["title"] or row["client_name"]: row for row in _ok(client.get("/inbox/conversations", headers=headers))}


def test_staff_who_edit_clients_read_and_answer(client, db, salon, headers_for):
    _write(db, salon, "+420777100100", "Can I move my visit?", client_id=salon["mine"]["id"], title="Mine")
    _write(db, salon, "+420777999888", "Do you do lashes?", title="+420777999888")
    _, sh = _staff(client, db, salon, headers_for, "desk.one@example.com", {"can_edit_clients": True})
    feed = _feed(client, sh)
    assert set(feed) == {"Mine", "+420777999888"}
    conversation = feed["Mine"]
    messages = _ok(client.get(f"/inbox/conversations/{conversation['id']}/messages", headers=sh))
    assert [m["text"] for m in messages] == ["Can I move my visit?"]
    assert client.post(f"/inbox/conversations/{conversation['id']}/messages", json={"text": "Sure"},
                       headers=sh).status_code == 200
    lead = feed["+420777999888"]
    attached = _ok(client.post(f"/inbox/conversations/{lead['id']}/client", json={"client_id": salon["other"]["id"]},
                               headers=sh))
    assert attached["client_id"] == salon["other"]["id"]
    # staff see the AI mode (to send its suggestions), only the owner changes it
    assert _ok(client.get("/inbox/ai-settings", headers=sh))["mode"] == "suggest"
    assert client.put("/inbox/ai-settings", json={"mode": "auto"}, headers=sh).status_code == 403


def test_staff_who_may_not_edit_clients_get_nothing(client, db, salon, headers_for):
    _write(db, salon, "+420777100100", "Hello", client_id=salon["mine"]["id"], title="Mine")
    _, sh = _staff(client, db, salon, headers_for, "desk.two@example.com", {"can_edit_clients": False})
    assert client.get("/inbox/conversations", headers=sh).status_code == 403


def test_staff_with_assigned_clients_see_only_theirs_and_leads(client, db, salon, headers_for):
    _write(db, salon, "+420777100100", "Mine here", client_id=salon["mine"]["id"], title="Mine")
    _write(db, salon, "+420777200200", "Other here", client_id=salon["other"]["id"], title="Other")
    _write(db, salon, "+420777999888", "A lead", title="Lead")
    _, sh = _staff(client, db, salon, headers_for, "desk.three@example.com",
                   {"can_edit_clients": True, "assigned_client_ids": [salon["mine"]["id"]]})
    feed = _feed(client, sh)
    assert set(feed) == {"Mine", "Lead"}
    hidden = _feed(client, salon["h"])["Other"]
    assert client.get(f"/inbox/conversations/{hidden['id']}/messages", headers=sh).status_code == 404
    assert client.post(f"/inbox/conversations/{hidden['id']}/messages", json={"text": "x"},
                       headers=sh).status_code == 404
    # nor can a lead be attached to a client they don't have
    assert client.post(f"/inbox/conversations/{feed['Lead']['id']}/client",
                       json={"client_id": salon["other"]["id"]}, headers=sh).status_code == 404


def test_hidden_contacts_hide_a_phone_used_as_the_title(client, db, salon, headers_for):
    _write(db, salon, "+420777999888", "A lead", title="+420777999888")
    _write(db, salon, "4242", "From Telegram", title="Olga", channel="telegram")
    employee, sh = _staff(client, db, salon, headers_for, "desk.four@example.com", {"can_edit_clients": True})
    role = _ok(client.post("/businesses/me/roles", json={"name": "Quiet desk", "sections": {
        "clients": "edit", "contacts": "view"}, "hide_contacts": True}, headers=salon["h"]))
    _ok(client.put(f"/employees/{employee['id']}", json={"role": role["ref"]}, headers=salon["h"]))
    titles = sorted(row["title"] for row in _ok(client.get("/inbox/conversations", headers=sh)))
    assert titles == ["Olga", "•••88"]
    assert "+420777999888" in {row["title"] for row in _ok(client.get("/inbox/conversations", headers=salon["h"]))}


def test_staff_translate_the_chats_they_answer_but_do_not_turn_it_on(client, db, salon, headers_for, monkeypatch):
    from app.api.core import chat_translation
    monkeypatch.setattr(chat_translation, "translate", lambda text, target: (f"[{target}] {text}", "vi"))
    _write(db, salon, "+420777100100", "Xin chao", client_id=salon["mine"]["id"], title="Mine")
    _write(db, salon, "+420777200200", "Hello", client_id=salon["other"]["id"], title="Other")
    ids = {title: row["id"] for title, row in _feed(client, salon["h"]).items()}
    _, sh = _staff(client, db, salon, headers_for, "desk.five@example.com",
                   {"can_edit_clients": True, "assigned_client_ids": [salon["mine"]["id"]]})
    assert client.put("/inbox/translation-settings", json={"enabled": True}, headers=sh).status_code == 403
    _ok(client.put("/inbox/translation-settings", json={"enabled": True}, headers=salon["h"]))
    settings = _ok(client.put("/inbox/translation-settings", json={"language": "en"}, headers=sh))
    assert settings["enabled"] is True and settings["language"] == "en"
    message = _ok(client.get(f"/inbox/conversations/{ids['Mine']}/messages", headers=sh))[0]
    translated = _ok(client.post(f"/inbox/conversations/{ids['Mine']}/messages/{message['id']}/translate", headers=sh))
    assert translated["translation"] == "[en] Xin chao"
    preview = _ok(client.post(f"/inbox/conversations/{ids['Mine']}/translation-preview", json={"text": "Hi"},
                              headers=sh))
    assert preview["language"] == "vi"
    # someone else's client stays closed here too
    assert client.post(f"/inbox/conversations/{ids['Other']}/translation-preview", json={"text": "Hi"},
                       headers=sh).status_code == 404
