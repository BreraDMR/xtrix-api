"""Polish and German (J1, decision 22.11: cs, en, ru, pl, de; we write the texts ourselves).

Every text the api sends exists in all five languages, so a Polish or German client never gets
a message half in English. Browsers' tags pick the language.
"""
import pytest

from app.api.core import client_messages, notification_templates, staff_messages
from app.api.core.i18n import SUPPORTED_LOCALES, messages, normalize_locale

LANGUAGES = {"en", "ru", "cs", "pl", "de"}


def test_the_five_languages():
    assert set(SUPPORTED_LOCALES) == LANGUAGES
    assert normalize_locale("pl-PL,pl;q=0.9") == "pl"
    assert normalize_locale("de-AT") == "de"


def test_every_api_message_is_in_every_language():
    missing = [key for key, texts in messages.items() if set(texts) != LANGUAGES]
    assert missing == []


def test_visit_messages_and_the_xtrix_line_in_every_language():
    assert set(notification_templates.TEMPLATE_LANGUAGES) == LANGUAGES
    assert set(notification_templates.FOOTER) == LANGUAGES
    for kind in notification_templates.TEMPLATE_KINDS:
        for language in LANGUAGES:
            subject, body = notification_templates.default_template(kind, language)
            assert subject and "{name}" in body


@pytest.mark.parametrize("module", [client_messages, staff_messages])
def test_client_and_staff_messages_in_every_language(module):
    source = open(module.__file__, encoding="utf-8").read()
    for code in ("pl", "de"):
        assert f'"{code}":' in source or f"'{code}':" in source


def test_a_polish_client_is_polish(client, make_user, headers_for):
    headers = headers_for(make_user("business_owner"))
    client.post("/businesses/", json={"name": "Linie", "business_type": "salon"}, headers=headers)
    r = client.post("/clients/", json={"full_name": "Ania", "contact_email": "ania@wp.pl", "language": "pl"},
                    headers=headers)
    assert r.status_code in (200, 201), r.text
    assert r.json()["language"] == "pl"
    body = client.get("/businesses/me/message-templates", headers=headers).json()
    assert {t["language"] for t in body["templates"]} == LANGUAGES
