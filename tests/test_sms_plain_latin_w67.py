"""W67: SMS in plain Latin - 160 characters a part instead of 70 (R24, its default option).

Czech, Slovak and Polish lose the diacritics the GSM alphabet lacks, every text its typographic quotes and dashes in an SMS, so the text fits the GSM
7-bit alphabet; Cyrillic and other scripts with no Latin spelling go as Unicode, as before. WhatsApp keeps the text.
`SMS_PLAIN_LATIN=false` sends as before. Parts are counted the way the networks bill them.
"""
import pytest
import requests

from app.api.core import notification_transport, sms_text
from app.api.core.config import settings
from app.api.core.notification_transport import (
    BulkGateConfig, BulkGateTransport, OutboundMessage, TwilioConfig, TwilioTransport,
)


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code, self.body, self.text = status_code, body, ""

    def json(self):
        return self.body


@pytest.fixture
def posts(monkeypatch):
    calls = []

    def post(url, json=None, data=None, timeout=None, **kwargs):
        calls.append(json if json is not None else data)
        return FakeResponse(200 if json is not None else 201, {"data": {"status": "accepted", "sms_id": "1"}, "sid": "SM1"})

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(notification_transport, "_transport", None)
    return calls


@pytest.mark.parametrize("text,plain", [
    ("Připomínka návštěvy zítra v 10:00 – Linie", "Pripominka navstevy zitra v 10:00 - Linie"),
    ("Dobrý deň, ďakujeme. Ľubica", "Dobry den, dakujeme. Lubica"),
    ("Przypomnienie: wizyta jutro, łóżko, Łódź, żółć", "Przypomnienie: wizyta jutro, lozko, Lodz, zolc"),
    # ß, ö, ü are GSM letters: German keeps them, only the typographic quotes go
    ("Erinnerung: Straße, Größe, „Termin“", "Erinnerung: Straße, Größe, \"Termin\""),
    ("It’s “done” … ok", "It's \"done\" ... ok"),
])
def test_latin_text_loses_its_diacritics(text, plain):
    assert sms_text.plain_latin(text) == plain
    assert sms_text.is_gsm7(sms_text.plain_latin(text))


def test_gsm_letters_and_other_scripts_stay():
    # é, ö, ü, ä, Ä, Ö, Ü, ñ, à are in the GSM alphabet itself; Cyrillic has no Latin spelling here
    assert sms_text.plain_latin("Café Müller, Señor à") == "Café Müller, Señor à"
    assert sms_text.is_gsm7("Café Müller, Señor à")
    assert sms_text.plain_latin("Напоминание о визите") == "Напоминание о визите"
    assert not sms_text.is_gsm7("Напоминание о визите")


@pytest.mark.parametrize("text,parts", [
    ("a" * 160, ("gsm7", 1)),
    ("a" * 161, ("gsm7", 2)),
    ("a" * 306, ("gsm7", 2)),
    ("a" * 307, ("gsm7", 3)),
    # the extended characters take two places
    ("€" * 80, ("gsm7", 1)),
    ("€" * 81, ("gsm7", 2)),
    ("č" * 70, ("unicode", 1)),
    ("č" * 71, ("unicode", 2)),
    ("č" * 134, ("unicode", 2)),
    ("", ("gsm7", 0)),
])
def test_parts_are_counted_as_the_networks_bill_them(text, parts):
    assert sms_text.sms_parts(text) == parts


def test_bulkgate_sends_czech_in_seven_bits(posts):
    BulkGateTransport(BulkGateConfig("1", "t", "Linie")).send(
        OutboundMessage(channel="sms", recipient="+420777999888", text="Připomínka návštěvy"))
    assert posts[0]["text"] == "Pripominka navstevy"
    assert posts[0]["unicode"] is False


def test_bulkgate_keeps_cyrillic_in_unicode(posts):
    BulkGateTransport(BulkGateConfig("1", "t", "Linie")).send(
        OutboundMessage(channel="sms", recipient="+420777999888", text="Напоминание"))
    assert posts[0]["text"] == "Напоминание" and posts[0]["unicode"] is True


def test_twilio_sms_is_plain_and_whatsapp_keeps_the_text(posts):
    transport = TwilioTransport(TwilioConfig("AC1", "tok", "+420700000000", "whatsapp:+420700000000"))
    transport.send(OutboundMessage(channel="sms", recipient="+420777999888", text="Zítra v 10:00"))
    transport.send(OutboundMessage(channel="whatsapp", recipient="+420777999888", text="Zítra v 10:00"))
    assert posts[0]["Body"] == "Zitra v 10:00"
    assert posts[1]["Body"] == "Zítra v 10:00"


def test_the_switch_off_sends_as_before(posts, monkeypatch):
    monkeypatch.setattr(settings, "sms_plain_latin", False)
    BulkGateTransport(BulkGateConfig("1", "t", "Linie")).send(
        OutboundMessage(channel="sms", recipient="+420777999888", text="Připomínka"))
    assert posts[0]["text"] == "Připomínka" and posts[0]["unicode"] is True


def test_an_emoji_does_not_double_a_latin_sms():
    # the birthday greeting starts with one: alone it sent the whole text as Unicode, two parts
    assert sms_text.plain_latin("🎉 Jana, všechno nejlepší! ✨") == "Jana, vsechno nejlepsi!"
    assert sms_text.plain_latin("Hi 👋 Jana") == "Hi Jana"
    # a text that goes as Unicode anyway keeps its emoji
    assert sms_text.plain_latin("🎉 Дорогая Jana") == "🎉 Дорогая Jana"


@pytest.mark.parametrize("kind", ["reminder", "birthday", "followup", "loyalty", "verification"])
@pytest.mark.parametrize("lang", ["en", "cs", "pl", "de"])
def test_the_salons_sms_fit_one_part_in_latin_languages(kind, lang):
    from datetime import datetime

    from app.api.core import client_messages
    short = client_messages.render(kind, lang, name="Kateřina Nováková", when=datetime(2026, 12, 24, 10, 0),
                                   service="Manikúra gelová", business_name="Studio Linie").short
    assert sms_text.sms_parts(sms_text.plain_latin(short)) == ("gsm7", 1), short
