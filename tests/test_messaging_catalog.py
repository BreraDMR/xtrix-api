"""K1: the "Messaging" tab next to CRM and AI - every kind of message Xtrix sends, the channels and what a message costs.

Messages are paid at cost, separately from the subscription (decisions 21.11 and 06.12): the salon connects its own
provider account and the provider bills it directly; email and Telegram are included.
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
    for paid in ("whatsapp", "sms"):
        assert channels[paid]["billing"] == "provider_account", paid
        assert channels[paid]["provider"], paid
        assert channels[paid]["unit_costs"], paid
    assert channels["whatsapp"]["provider"] == "twilio"
    assert channels["sms"]["provider"] == "bulkgate"
    assert channels["email"]["unit_costs"] == [] and channels["telegram"]["unit_costs"] == []


def test_message_costs_are_the_providers_prices_by_country(client):
    channels = {item["channel"]: item for item in _catalog(client)["channels"]}
    sms = {cost["country"]: cost for cost in channels["sms"]["unit_costs"]}
    assert set(sms) == {"CZ", "PL", "DE"}
    assert (sms["CZ"]["currency"], sms["PL"]["currency"], sms["DE"]["currency"]) == ("CZK", "PLN", "EUR")
    for cost in sms.values():
        assert Decimal(cost["price_from"]) <= Decimal(cost["price_to"])
    assert Decimal(sms["CZ"]["price_to"]) <= Decimal("1.10")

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
