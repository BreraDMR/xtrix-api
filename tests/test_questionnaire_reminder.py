"""W69: the visit reminder carries the questionnaire link (altegio-klienty.md p. 18).

Off by default. Switched on, a reminder for a visit whose service has a published questionnaire and no
answer yet gets a line with a one-visit link; the link opens the same form staff hand out by hand.
"""
from datetime import datetime
from urllib.parse import unquote

import pytest

from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visit import Visit
from tests import test_message_templates
from tests.test_message_templates import FOOTER, _ok, _render
from tests.test_questionnaires import ANSWERS, FIELDS

salon = test_message_templates.salon  # a Manikura visit in a salon called Linie, client Jana Nova

LINE = {"en": "Please fill in the questionnaire before your visit:", "ru": "Пожалуйста, заполните анкету до визита:",
        "cs": "Před návštěvou prosím vyplňte dotazník:", "pl": "Przed wizytą prosimy wypełnić kwestionariusz:",
        "de": "Bitte füllen Sie vor Ihrem Termin den Fragebogen aus:"}


def _publish(client, db, salon):
    service_id = db.get(Visit, salon["visit_id"]).service_id
    template = _ok(client.post("/businesses/me/questionnaires/", json={"name": "Intake", "fields": FIELDS},
                               headers=salon["headers"]))
    _ok(client.post(f"/businesses/me/questionnaires/{template['id']}/publish", json={"service_id": service_id},
                    headers=salon["headers"]))


def _switch_on(client, salon):
    r = client.put("/businesses/me/features/questionnaire_reminder", json={"enabled": True}, headers=salon["headers"])
    assert r.status_code == 200, r.text


def _link(text):
    marker = "/questionnaire#token="
    assert marker in text
    return unquote(text.split(marker, 1)[1].split()[0])


def test_off_by_default(client, db, salon):
    _publish(client, db, salon)
    message = _render(db, salon)
    assert "/questionnaire#token=" not in message.text


@pytest.mark.parametrize("language", ["en", "ru", "cs", "pl", "de"])
def test_the_reminder_carries_a_working_questionnaire_link(client, db, salon, language):
    _publish(client, db, salon)
    _switch_on(client, salon)
    message = _render(db, salon, language)
    assert LINE[language] in message.text
    # the Xtrix line stays last; both links are clickable
    assert message.text.rstrip().endswith(FOOTER[language])
    token = _link(message.text)
    assert 'href="' in message.html and "/questionnaire#token=" in message.html and "/manage#token=" in message.html
    db.commit()
    form = client.get("/public/questionnaires", headers={"X-Questionnaire-Token": token})
    assert form.status_code == 200, form.text


def test_only_reminders_get_the_line(client, db, salon):
    _publish(client, db, salon)
    _switch_on(client, salon)
    assert "/questionnaire#token=" not in _render(db, salon, kind="booking_created").text
    assert "/questionnaire#token=" not in _render(db, salon, kind="booking_changed").text


def test_no_questionnaire_for_the_service_no_line(client, db, salon):
    _switch_on(client, salon)
    assert "/questionnaire#token=" not in _render(db, salon).text


def test_an_answered_questionnaire_is_not_asked_again(client, db, salon):
    _publish(client, db, salon)
    _switch_on(client, salon)
    token = _link(_render(db, salon).text)
    db.commit()
    answered = client.post("/public/questionnaires/answers", headers={"X-Questionnaire-Token": token},
                           json={"health_consent": True, "answers": ANSWERS})
    assert answered.status_code == 200, answered.text
    assert "/questionnaire#token=" not in _render(db, salon).text


def test_telegram_reminder_gets_the_line_too(client, db, salon):
    _publish(client, db, salon)
    _switch_on(client, salon)
    row = NotificationOutbox(business_id=salon["business_id"], visit_id=salon["visit_id"], kind="booking_reminder",
                             event_key=f"t:tg:q:{datetime.utcnow().timestamp()}", channel="telegram", recipient="1",
                             language="cs", payload={"business_name": "Linie", "client_name": "Jana Nova"})
    db.add(row)
    db.flush()
    from app.api.core import notification_templates
    assert LINE["cs"] in notification_templates.render_outbox_notification(db, row).text


def test_staff_cannot_turn_it_on_without_questionnaires(client, salon):
    assert client.put("/businesses/me/features/questionnaires", json={"enabled": False},
                      headers=salon["headers"]).status_code == 200
    r = client.put("/businesses/me/features/questionnaire_reminder", json={"enabled": True}, headers=salon["headers"])
    assert r.status_code == 409, r.text
