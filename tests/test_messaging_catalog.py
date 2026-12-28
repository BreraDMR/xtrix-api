"""K1: the "Messaging" tab next to CRM and AI - every kind of message Xtrix sends, the channels and what a message costs.

Messages are paid separately from the subscription; email and Telegram are included. WhatsApp goes through the salon's
own provider account, which bills it directly (decisions 21.11 and 06.12). SMS are sold by Xtrix in packs (XT-1230),
so the catalogue shows our price for one SMS and no longer the provider's price per country.
"""
from decimal import Decimal


def _catalog(client):
    response = client.get("/offers/messaging")
    assert response.status_code == 200, response.text
    return response.json()


def test_messaging_catalog_is_public_and_lists_every_channel(client):
    body = _catalog(client)
    assert body["version"]
    channels = {item["channel"]: item for item in body["channels"]}
    assert set(channels) == {"email", "telegram", "whatsapp", "sms"}

    assert channels["email"]["billing"] == "included"
    assert channels["telegram"]["billing"] == "included"
    assert channels["whatsapp"]["billing"] == "provider_account" and channels["whatsapp"]["provider"] == "twilio"
    assert channels["whatsapp"]["unit_costs"]
    assert channels["sms"]["billing"] == "prepaid_packs" and channels["sms"]["provider"] is None
    assert channels["sms"]["provider_fee"] is None
    assert channels["email"]["unit_costs"] == [] and channels["telegram"]["unit_costs"] == []


def test_an_sms_costs_what_the_packs_make_it(client):
    channels = {item["channel"]: item for item in _catalog(client)["channels"]}
    [cost] = channels["sms"]["unit_costs"]
    assert (cost["country"], cost["currency"]) == ("CZ", "CZK")
    # 6490 for 5000 and 490 for 300
    assert (Decimal(cost["price_from"]), Decimal(cost["price_to"])) == (Decimal("1.30"), Decimal("1.63"))


def test_whatsapp_costs_are_the_providers_prices_by_country(client):
    channels = {item["channel"]: item for item in _catalog(client)["channels"]}
    whatsapp = {cost["country"]: cost for cost in channels["whatsapp"]["unit_costs"]}
    assert set(whatsapp) == {"CZ", "PL", "DE"}
    assert all(cost["currency"] == "EUR" and cost["purpose"] == "service" for cost in whatsapp.values())
    assert Decimal(whatsapp["CZ"]["price_from"]) == Decimal("0.0175")
    fee = channels["whatsapp"]["provider_fee"]
    assert fee is not None and fee["currency"] == "USD" and Decimal(fee["price"]) > 0


def test_every_kind_of_message_says_its_purpose_and_channels(client):
    body = _catalog(client)
    kinds = {item["kind"]: item for item in body["kinds"]}
    assert {"booking_created", "booking_reminder", "booking_changed", "booking_cancelled",
            "waitlist_offer", "client_portal_login", "campaign", "chat_reply"} <= set(kinds)
    assert kinds["campaign"]["purpose"] == "marketing"
    assert kinds["booking_reminder"]["purpose"] == "service"
    channel_names = {item["channel"] for item in body["channels"]}
    for item in kinds.values():
        assert item["channels"] and set(item["channels"]) <= channel_names, item


def test_messaging_is_not_an_offer_code(client):
    """The route is fixed; it must not fall into GET /offers/{code}."""
    assert client.get("/offers/messaging").json().get("channels")
    assert client.get("/offers/no_such_offer").status_code == 404
