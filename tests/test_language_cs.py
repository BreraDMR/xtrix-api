"""Czech is `cs` everywhere (J1): ISO 639-1, as browsers send it. `cz` is the old code.

The API still takes `cz` from old web and mobile builds and stores and answers `cs`; rows saved
with `cz` are moved by the migration.
"""
from app.api.core.i18n import _, normalize_locale


def test_both_codes_and_browser_tags_mean_czech():
    assert normalize_locale("cs") == "cs"
    assert normalize_locale("cs-CZ,cs;q=0.9,en;q=0.8") == "cs"
    assert normalize_locale("cz") == "cs"
    assert _("not_allowed", "cz") == _("not_allowed", "cs") != _("not_allowed", "en")


def test_staff_language_saved_as_cz_comes_back_as_cs(client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    for given in ("cz", "cs"):
        r = client.put("/user-preferences/me", json={"language": given}, headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["language"] == "cs"


def test_a_client_written_with_cz_is_czech(client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers)
    r = client.post("/clients/", json={"full_name": "Jana", "contact_email": "jana@seznam.cz", "language": "cz"},
                    headers=headers)
    assert r.status_code in (200, 201), r.text
    assert r.json()["language"] == "cs"


def test_message_templates_come_in_cs(client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers)
    body = client.get("/businesses/me/message-templates", headers=headers).json()
    assert {t["language"] for t in body["templates"]} == {"en", "ru", "cs", "pl", "de"}
    assert set(body["footer"]) == {"en", "ru", "cs", "pl", "de"}


def test_the_contract_has_no_cz_left():
    import json
    spec = json.dumps(json.load(open("openapi.json")))
    assert '"cz"' not in spec
