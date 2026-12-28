"""Short SMS texts for visit messages (XT-1227).

The e-mail text cost two parts in Czech and four in Russian. An SMS leaves from a number nobody knows, so it opens
with the salon's name, says one thing and carries a short link; the wording that fits one billed part wins.
"""
from datetime import datetime, timedelta

import pytest

from app.api.core import notification_templates, notification_transport
from app.api.core.config import settings
from app.db.models.booking_manage_token import BookingManageToken
from app.db.models.business import Business
from app.db.models.message_template import MessageTemplate
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visit import Visit

LANGUAGES = ("en", "ru", "cs", "pl", "de")
KINDS = ("booking_created", "booking_reminder", "booking_changed", "booking_cancelled")
# 13:30 UTC is 14:30 in Prague in December
START = datetime(2026, 12, 29, 13, 30)


@pytest.fixture
def visit(client, db, make_user, headers_for, monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "https://xtrix.cz/")
    owner = make_user("business_owner")
    headers = headers_for(owner)
    business_id = client.post("/businesses/", json={"name": "Studio Linie", "business_type": "salon"},
                              headers=headers).json()["id"]
    db.get(Business, business_id).timezone = "Europe/Prague"
    person = client.post("/clients/", json={"full_name": "Jana Nova", "contact_phone": "+420777555444"},
                         headers=headers).json()
    row = Visit(business_id=business_id, client_id=person["id"], specialist_id=owner.id, date_start=START,
                date_end=START + timedelta(hours=1), status="planned", price=500)
    db.add(row)
    db.commit()
    return row


def _row(visit, kind="booking_reminder", language="cs", channel="sms", **payload):
    return NotificationOutbox(
        business_id=visit.business_id, visit_id=visit.id, event_key=f"visit:{visit.id}:{kind}", kind=kind,
        channel=channel, recipient="+420777555444", language=language, payload={
            "business_name": "Studio Linie", "business_timezone": "Europe/Prague", "client_name": "Jana Nova",
            "service_name": "Manikúra gelová", "start": START.isoformat(), **payload})


def _text(db, row):
    return notification_templates.render_outbox_notification(db, row).text


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("language", LANGUAGES)
def test_every_visit_sms_is_one_part_and_opens_with_the_salon(db, visit, kind, language):
    text = _text(db, _row(visit, kind, language))
    assert text.startswith("Studio Linie: ")
    assert "29.12. 14:30" in text and "2026" not in text
    assert notification_transport.billed_parts(text) == 1, text
    assert "\n" not in text and "Xtrix" not in text and "Jana" not in text


@pytest.mark.parametrize("language", ("en", "cs", "pl", "de"))
def test_latin_languages_have_room_for_the_service(db, visit, language):
    for kind in KINDS:
        assert "Manikúra gelová" in _text(db, _row(visit, kind, language))


def test_the_link_is_short_and_works_and_only_its_hash_is_kept(client, db, visit):
    text = _text(db, _row(visit))
    link = text.rsplit(" ", 1)[1]
    base, _, token = link.partition("#")
    assert base == "https://xtrix.cz/m" and len(token) == 16
    stored = db.query(BookingManageToken).filter_by(visit_id=visit.id).one()
    assert token not in stored.token_hash and len(stored.token_hash) == 64
    from app.api.core import booking_manage_access
    assert booking_manage_access.resolve_token(db, token)[1].id == visit.id


def test_a_short_token_never_ends_with_a_sign_phones_cut_off():
    from app.api.core import booking_manage_access
    tokens = {booking_manage_access.sms_token() for _ in range(2000)}
    assert len(tokens) == 2000 and all(len(token) == 16 and token[-1].isalnum() for token in tokens)


def test_other_channels_keep_the_long_link(db, visit):
    text = _text(db, _row(visit, channel="whatsapp"))
    token = text.split("/manage#token=")[1].split()[0]
    assert len(token) == 43


def test_a_cancelled_visit_has_nothing_to_manage(db, visit):
    text = _text(db, _row(visit, "booking_cancelled"))
    assert "http" not in text and text.endswith(".")
    assert db.query(BookingManageToken).count() == 0


def test_a_long_service_is_left_out_before_the_salons_name_suffers(db, visit):
    text = _text(db, _row(visit, service_name="Kompletní ošetření pleti s masáží obličeje a dekoltu, 90 minut"))
    assert text.startswith("Studio Linie: ") and "Kompletní" not in text
    assert notification_transport.billed_parts(text) == 1


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_long_salon_name_is_cut_to_keep_one_part(db, visit, language):
    name = "Салон красоты и здоровья Екатерины Великой на Виноградах" if language == "ru" else "Studio " * 15 + "Linie"
    text = _text(db, _row(visit, language=language, business_name=name))
    assert notification_transport.billed_parts(text) == 1, text
    assert text.split(":")[0] and name.startswith(text.split(":")[0])
    assert "29.12. 14:30" in text and "/m#" in text


def test_without_plain_latin_the_parts_are_counted_as_unicode(db, visit, monkeypatch):
    monkeypatch.setattr(settings, "sms_plain_latin", False)
    text = _text(db, _row(visit))
    assert notification_transport.sms_body(text) == text
    # 70 characters are not enough for this one either way, so the service costs nothing extra
    assert notification_transport.billed_parts(text) == 2 and "Manikúra" in text


def test_the_salons_own_template_and_the_extras_stay_out(db, visit):
    db.add(MessageTemplate(business_id=visit.business_id, kind="booking_reminder", language="cs", subject="Own",
                           body="My own text {link}"))
    db.commit()
    text = _text(db, _row(visit))
    assert "My own text" not in text and "Odesláno" not in text


def test_an_unknown_language_falls_back(db, visit):
    unknown, russian = _text(db, _row(visit, language=None)), _text(db, _row(visit, language="ru"))
    # the token at the end is new every time
    assert unknown[:-16] == russian[:-16]


@pytest.mark.parametrize("text,plain,parts", [
    ("č" * 160, True, 1), ("č" * 71, False, 2), ("é" * 71, True, 1), ("é" * 71, False, 2), ("a" * 161, True, 2),
    ("Ж" * 71, True, 2),
])
def test_billed_parts_follow_what_is_really_sent(monkeypatch, text, plain, parts):
    monkeypatch.setattr(settings, "sms_plain_latin", plain)
    assert notification_transport.billed_parts(text) == parts
