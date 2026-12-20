"""Salon message templates (C3): the owner rewrites visit messages per language; Xtrix signs them.

Only known placeholders are accepted and they are filled by plain substitution, so a template can
never reach into Python objects the way str.format would let it. The "Sent from Xtrix" line is
added by the renderer, after the salon's text, on default and salon templates alike (decision 22.11).
"""
from datetime import datetime, timedelta

import pytest

from app.api.core import notification_templates
from app.db.models.notification_outbox import NotificationOutbox

FOOTER = {"en": "Sent from Xtrix", "ru": "Отправлено из Xtrix", "cs": "Odesláno z Xtrix", "pl": "Wysłano z Xtrix",
          "de": "Gesendet mit Xtrix"}


def _ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.fixture
def salon(client, make_user, headers_for):
    owner = make_user("business_owner")
    h = headers_for(owner)
    business = _ok(client.post("/businesses/", json={"name": "Linie", "business_type": "salon",
                                                     "timezone": "Europe/Prague"}, headers=h))
    person = _ok(client.post("/clients/", json={"full_name": "Jana Nova", "contact_email": "jana@seznam.cz"}, headers=h))
    service = _ok(client.post("/services/", json={"name": "Manikura", "price": 500, "duration_minutes": 60,
                                                  "specialist_id": owner.id}, headers=h))
    start = (datetime.utcnow() + timedelta(days=3)).replace(hour=9, minute=0, second=0, microsecond=0)
    visit = _ok(client.post("/visits/", json={"client_id": person["id"], "specialist_id": owner.id,
                                              "service_id": service["id"], "date_start": start.isoformat(),
                                              "date_end": (start + timedelta(hours=1)).isoformat(), "price": 500},
                            headers=h))
    return {"owner": owner, "headers": h, "business_id": business["id"], "visit_id": visit["id"]}


def _render(db, salon, language="en", kind="booking_reminder"):
    row = NotificationOutbox(business_id=salon["business_id"], visit_id=salon["visit_id"], kind=kind,
                             event_key=f"t:{kind}:{language}:{datetime.utcnow().timestamp()}", channel="email",
                             recipient="jana@seznam.cz", language=language,
                             payload={"business_name": "Linie", "client_name": "Jana Nova", "service_name": "Manikura",
                                      "business_timezone": "Europe/Prague",
                                      "start": (datetime.utcnow() + timedelta(days=3)).isoformat()})
    db.add(row)
    db.flush()
    return notification_templates.render_outbox_notification(db, row)


@pytest.mark.parametrize("language", ["en", "ru", "cs"])
def test_default_messages_carry_the_xtrix_line_after_the_salons_text(db, salon, language):
    message = _render(db, salon, language)
    assert message.text.rstrip().endswith(FOOTER[language])
    assert "Jana Nova" in message.text
    assert FOOTER[language] in message.html


def test_the_owners_template_replaces_the_default(client, db, salon):
    r = client.put("/businesses/me/message-templates", headers=salon["headers"],
                   json={"kind": "booking_reminder", "language": "en", "subject": "See you, {name}", "body": "Hi {name}! {service} at {team}, {when}.\n{link}"})
    assert r.status_code == 200, r.text
    message = _render(db, salon, "en")
    assert message.subject == "See you, Jana Nova"
    assert message.text.startswith("Hi Jana Nova! Manikura at Linie, ")
    assert "/manage#token=" in message.text
    assert message.text.rstrip().endswith(FOOTER["en"])
    # other languages keep the default
    assert _render(db, salon, "ru").subject == "Напоминание о визите"


@pytest.mark.parametrize("body", ["Hi {name.__class__}", "Hi {secret}", "Hi {0}", "Hi {name", "Hi }{", "Hi {{name}}"])
def test_only_known_placeholders_are_accepted(client, salon, body):
    r = client.put("/businesses/me/message-templates", headers=salon["headers"],
                   json={"kind": "booking_reminder", "language": "en", "subject": "Hi", "body": body})
    assert r.status_code == 422, r.text


def test_the_list_shows_defaults_and_what_the_salon_changed(client, salon):
    client.put("/businesses/me/message-templates", headers=salon["headers"],
                   json={"kind": "booking_created", "language": "cs", "subject": "Máme vás", "body": "Dobrý den, {name}. {link}"})
    body = _ok(client.get("/businesses/me/message-templates", headers=salon["headers"]))
    assert body["variables"] == ["name", "when", "service", "team", "link", "sign"]
    assert body["footer"] == FOOTER
    items = {(t["kind"], t["language"]): t for t in body["templates"]}
    assert len(items) == 4 * 5
    changed = items[("booking_created", "cs")]
    assert changed["customized"] is True and changed["subject"] == "Máme vás"
    assert changed["default_subject"] != "Máme vás"
    assert items[("booking_reminder", "en")]["customized"] is False


def test_reset_brings_the_default_back(client, db, salon):
    client.put("/businesses/me/message-templates", headers=salon["headers"],
                   json={"kind": "booking_reminder", "language": "en", "subject": "Custom", "body": "Hi {name}"})
    r = client.delete("/businesses/me/message-templates", headers=salon["headers"],
                      params={"kind": "booking_reminder", "language": "en"})
    assert r.status_code == 204
    assert _render(db, salon, "en").subject == "Appointment reminder"


def test_preview_fills_sample_values_and_the_footer(client, salon):
    r = client.post("/businesses/me/message-templates/preview", headers=salon["headers"],
                    json={"kind": "booking_reminder", "language": "ru", "subject": "Ждём, {name}",
                          "body": "{name}, ждём вас {when} в {team}."})
    body = _ok(r)
    assert body["subject"].startswith("Ждём, ") and "{name}" not in body["subject"]
    assert "Linie" in body["text"] and body["text"].rstrip().endswith(FOOTER["ru"])


def test_another_salons_template_stays_with_it(client, db, salon, make_user, headers_for):
    other = make_user("business_owner")
    oh = headers_for(other)
    client.post("/businesses/", json={"name": "Jiny", "business_type": "salon"}, headers=oh)
    _ok(client.put("/businesses/me/message-templates", headers=oh,
                   json={"kind": "booking_reminder", "language": "en", "subject": "Other salon", "body": "Hi {name}"}))
    assert _render(db, salon, "en").subject == "Appointment reminder"


def test_staff_can_not_change_templates(client, db, salon, make_user, headers_for):
    r = client.post("/employees/create-with-user", headers=salon["headers"], json={
        "full_name": "Eva Master", "email": "eva.master@seznam.cz", "phone": "+420777555444",
        "position": "Stylist", "base_salary": 1000})
    employee = _ok(r)
    from app.db.models.user import User
    staff = db.get(User, (employee.get("employee", employee)).get("employee_user_id") or employee.get("user_id"))
    r = client.put("/businesses/me/message-templates", headers=headers_for(staff),
                   json={"kind": "booking_reminder", "language": "en", "subject": "Hi", "body": "Hi {name}"})
    assert r.status_code == 403
