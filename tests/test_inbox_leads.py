"""A lead in the inbox gets attached to a client card of the salon (C5, third slice).

Attaching ties the chat to the client too, so visit messages reach them in the salon's bot from
then on. Only a client of the same salon, only the salon's own conversation.
"""
from app.db.models.client_telegram_link import ClientTelegramLink
from tests.test_inbox import _secret, _write
from tests.test_salon_telegram_messages import (  # noqa: F401 - fixtures
    _bot, _client, _ok, live, salon,
)


def _lead(client, salon, live, chat_id=888):  # noqa: F811
    account_id = _bot(client, salon)
    _write(client, account_id, _secret(live), "Hi, do you do lashes?", chat_id=chat_id, name="Olga")
    return _ok(client.get("/inbox/conversations", headers=salon["headers"]))[0]["id"]


def test_the_owner_attaches_a_lead_to_a_client(client, db, live, salon):  # noqa: F811
    conversation_id = _lead(client, salon, live)
    client_id = _client(client, db, salon, chat_id=None)
    body = _ok(client.post(f"/inbox/conversations/{conversation_id}/client", headers=salon["headers"],
                           json={"client_id": client_id}))
    assert body["client_id"] == client_id and body["client_name"] == "Jana Nova"
    link = db.query(ClientTelegramLink).one()
    assert (link.business_id, link.client_id, link.chat_id) == (salon["business_id"], client_id, 888)


def test_a_client_of_another_salon_can_not_be_attached(client, db, live, salon, make_user, headers_for):  # noqa: F811
    conversation_id = _lead(client, salon, live)
    other = make_user("business_owner")
    oh = headers_for(other)
    client.post("/businesses/", json={"name": "Jiny", "business_type": "salon"}, headers=oh)
    stranger = _ok(client.post("/clients/", json={"full_name": "Petra", "contact_email": "p@seznam.cz"}, headers=oh))
    r = client.post(f"/inbox/conversations/{conversation_id}/client", headers=salon["headers"],
                    json={"client_id": stranger["id"]})
    assert r.status_code == 404
    assert db.query(ClientTelegramLink).count() == 0
    # and the other salon can't touch this conversation either
    assert client.post(f"/inbox/conversations/{conversation_id}/client", headers=oh,
                       json={"client_id": stranger["id"]}).status_code == 404
