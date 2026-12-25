"""R3: a new salon gets a real time zone, not UTC by accident.

The time zone sent at creation wins (the web sends the owner's browser zone). Left out: the zone of the owner's salon
they work in now, else the zone of the currency's country, else UTC. It can be changed later.
"""
import pytest


def _create(client, headers, **body):
    response = client.post("/businesses/", json={"name": "Zone Salon", "business_type": "salon", **body}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def owner(make_user, headers_for):
    return headers_for(make_user("business_owner", full_name="Zone Owner", email="zone.owner@example.com"))


def test_the_sent_time_zone_wins(client, owner):
    assert _create(client, owner, currency="CZK", timezone="America/New_York")["timezone"] == "America/New_York"


@pytest.mark.parametrize("currency, zone", [("CZK", "Europe/Prague"), ("PLN", "Europe/Warsaw"), ("EUR", "UTC")])
def test_without_a_zone_the_currency_country_decides(client, owner, currency, zone):
    assert _create(client, owner, currency=currency)["timezone"] == zone


def test_a_second_salon_takes_the_zone_of_the_first(client, owner):
    _create(client, owner, currency="EUR", timezone="Europe/Berlin")
    assert _create(client, owner, name="Second Zone Salon")["timezone"] == "Europe/Berlin"


def test_the_zone_can_be_changed(client, owner):
    salon = _create(client, owner, currency="CZK")
    changed = client.put(f"/businesses/{salon['id']}", json={"timezone": "Europe/Vienna"}, headers=owner)
    assert changed.status_code == 200, changed.text
    assert changed.json()["timezone"] == "Europe/Vienna"
