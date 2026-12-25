"""J1 «язык по местоположению»: a foreign phone number picks the new client's language.

Only foreign numbers: a +420 client of a Prague salon keeps the salon's language (a Russian-speaking
salon in Prague has many Russian speakers with Czech numbers). Where the salon is comes from its
time zone; without a known one there is no guess.
"""
import pytest

from app.api.core.client_language import calling_code, phone_language
from app.db.models.business import Business
from app.db.models.client import Client
from tests.tenant_world import build_tenant
from tests.test_import_altegio import _altegio_xlsx, _upload
from tests.test_imports import _confirm


@pytest.mark.parametrize("phone,code", [
    ("+420777000111", "420"), ("+48601000111", "48"), ("+4915112345678", "49"), ("+79161234567", "7"),
    ("+375291234567", "375"), ("+380501234567", "380"), ("+12025550123", "1"),
    ("777000111", None), ("+4201", None), (None, None), ("", None),
])
def test_calling_code(phone, code):
    assert calling_code(phone) == code


@pytest.mark.parametrize("phone,timezone,language", [
    ("+48601000111", "Europe/Prague", "pl"),
    ("+4915112345678", "Europe/Prague", "de"),
    ("+436641234567", "Europe/Prague", "de"),
    ("+79161234567", "Europe/Prague", "ru"),
    ("+447700900123", "Europe/Prague", "en"),
    ("+420777000111", "Europe/Warsaw", "cs"),
    ("+421901123456", "Europe/Prague", "cs"),
    # the salon's own country: no guess, the salon's language decides
    ("+420777000111", "Europe/Prague", None),
    ("+48601000111", "Europe/Warsaw", None),
    # no language of ours for it
    ("+380501234567", "Europe/Prague", None),
    ("+41791234567", "Europe/Prague", None),
    # nothing known about where the salon is
    ("+48601000111", "UTC", None),
    ("+48601000111", None, None),
    # a local number has no country
    ("601000111", "Europe/Prague", None),
])
def test_phone_language(phone, timezone, language):
    assert phone_language(phone, timezone) == language


def _prague_salon(client, db, make_user, headers_for, name, prefix, ui_language="ru"):
    world = build_tenant(client, make_user, headers_for, name, prefix)
    db.query(Business).filter(Business.id == world["business"]["id"]).update({"timezone": "Europe/Prague"})
    db.commit()
    assert client.put("/user-preferences/me", json={"language": ui_language},
                      headers=world["headers"]).status_code == 200
    return world


def test_a_foreign_client_gets_their_language(client, db, make_user, headers_for):
    world = _prague_salon(client, db, make_user, headers_for, "Alpha", "+42070091")
    r = client.post("/clients/", json={"full_name": "Anna Kowalska", "contact_phone": "+48601000911"},
                    headers=world["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["language"] == "pl"
    # the number may come only in the contacts list; the primary one counts
    r = client.post("/clients/", headers=world["headers"], json={
        "full_name": "Hans Müller",
        "contacts": [{"kind": "phone", "value": "+420777000912"},
                     {"kind": "phone", "value": "+4915112300912", "is_primary": True}]})
    assert r.status_code == 200, r.text
    assert r.json()["language"] == "de"


def test_a_local_client_keeps_the_salons_language(client, db, make_user, headers_for):
    world = _prague_salon(client, db, make_user, headers_for, "Alpha", "+42070092")
    r = client.post("/clients/", json={"full_name": "Olga", "contact_phone": "+420777000921"},
                    headers=world["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["language"] == "ru"
    # an explicit choice still wins over the number
    r = client.post("/clients/", json={"full_name": "Jan", "contact_phone": "+48601000922", "language": "cs"},
                    headers=world["headers"])
    assert r.json()["language"] == "cs"


def test_a_salon_without_a_known_place_does_not_guess(client, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070093")
    assert client.put("/user-preferences/me", json={"language": "cs"}, headers=world["headers"]).status_code == 200
    r = client.post("/clients/", json={"full_name": "Anna", "contact_phone": "+48601000931"},
                    headers=world["headers"])
    assert r.json()["language"] == "cs"


def test_imported_foreign_clients_get_their_language(client, db, make_user, headers_for):
    world = _prague_salon(client, db, make_user, headers_for, "Alpha", "+42070094")
    rows = [["Anna Kowalska", 48601000941, None, None, None, None, "F", None, None, None, None],
            ["Olga Ivanova", 420777000942, None, None, None, None, "F", None, None, None, None]]
    body = _upload(client, world["headers"], _altegio_xlsx(rows)).json()
    assert client.put(f"/businesses/me/imports/{body['id']}/mapping", json={"mapping": body["suggested_mapping"]},
                      headers=world["headers"]).status_code == 200
    batch = client.post(f"/businesses/me/imports/{body['id']}/preview", json={"duplicate_policy": "skip"},
                        headers=world["headers"]).json()
    assert _confirm(client, world["headers"], batch).status_code == 200
    db.expire_all()
    by_name = {c.full_name: c.language for c in db.query(Client).filter(
        Client.full_name.in_(["Anna Kowalska", "Olga Ivanova"]))}
    assert by_name == {"Anna Kowalska": "pl", "Olga Ivanova": "ru"}
