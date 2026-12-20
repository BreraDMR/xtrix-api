"""D6: a client subscribed to the salon's marketing can opt out from any email, visit messages included.

The visit message itself stays (it is not marketing); only clients who agreed to marketing get the line,
and the link turns marketing off - never the visit messages.
"""
from datetime import datetime

import pytest

from app.api.core import campaign_service
from app.db.models.marketing_consent import MarketingConsent
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.visit import Visit
from tests import test_message_templates
from tests.test_message_templates import FOOTER, _render

salon = test_message_templates.salon  # the same visit in a salon called Linie

OPT_OUT = {"en": "Unsubscribe from Linie offers", "ru": "Отписаться от предложений Linie",
           "cs": "Odhlásit nabídky od Linie", "pl": "Wypisz się z ofert Linie", "de": "Angebote von Linie abbestellen"}


def _subscribe(db, salon):
    visit = db.get(Visit, salon["visit_id"])
    consent = campaign_service.record_consent(db, business_id=salon["business_id"], client_id=visit.client_id,
                                              source="test")
    db.flush()
    return consent


@pytest.mark.parametrize("language", ["en", "ru", "cs", "pl", "de"])
def test_a_subscribed_client_gets_the_opt_out_link_in_visit_mail(db, salon, language):
    consent = _subscribe(db, salon)
    message = _render(db, salon, language)
    link = campaign_service.unsubscribe_link(consent.id)
    assert OPT_OUT[language] in message.text and link in message.text
    # the Xtrix line stays last; the link is clickable next to the manage link
    assert message.text.rstrip().endswith(FOOTER[language])
    assert f'href="{link}"' in message.html.replace("&amp;", "&") and "/manage#token=" in message.html


def test_no_consent_no_line(db, salon):
    message = _render(db, salon)
    assert "/unsubscribe#token=" not in message.text


def test_a_revoked_consent_drops_the_line_and_the_link_keeps_visit_mail(db, salon, client):
    consent = _subscribe(db, salon)
    link = campaign_service.unsubscribe_link(consent.id)
    db.commit()
    token = link.split("#token=")[1]
    from urllib.parse import unquote
    assert client.post("/public/campaigns/unsubscribe", json={"token": unquote(token)}).status_code == 200
    db.expire_all()
    assert db.get(MarketingConsent, consent.id).status == "unsubscribed"
    message = _render(db, salon)
    assert "/unsubscribe#token=" not in message.text and "Jana Nova" in message.text


def test_telegram_visit_messages_stay_as_they_are(db, salon):
    _subscribe(db, salon)
    row = NotificationOutbox(business_id=salon["business_id"], visit_id=salon["visit_id"], kind="booking_reminder",
                             event_key=f"t:tg:{datetime.utcnow().timestamp()}", channel="telegram", recipient="1",
                             language="en", payload={"business_name": "Linie", "client_name": "Jana Nova"})
    db.add(row)
    db.flush()
    from app.api.core import notification_templates
    assert "/unsubscribe#token=" not in notification_templates.render_outbox_notification(db, row).text
