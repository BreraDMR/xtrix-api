"""W69: the visit reminder carries the questionnaire link (altegio-klienty.md p. 18).

Off by default - it changes what real clients receive. A salon turns on "questionnaire_reminder"
and every reminder for a visit whose service has a published questionnaire, not answered yet,
gets one more line with a one-visit link - the same link staff copy by hand
(POST /visits/{id}/questionnaire-token). Answered already, or no questionnaire: nothing changes.
"""
from datetime import timedelta
from typing import Optional
from urllib.parse import quote

from sqlalchemy.orm import Session

from app.api.core import features, questionnaire_access
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.questionnaire_response import QuestionnaireResponse
from app.db.models.visit import Visit

FEATURE = "questionnaire_reminder"

LINES = {
    "en": "Please fill in the questionnaire before your visit: {link}",
    "ru": "Пожалуйста, заполните анкету до визита: {link}",
    "cs": "Před návštěvou prosím vyplňte dotazník: {link}",
    "pl": "Przed wizytą prosimy wypełnić kwestionariusz: {link}",
    "de": "Bitte füllen Sie vor Ihrem Termin den Fragebogen aus: {link}",
}


def questionnaire_link(db: Session, visit: Visit) -> Optional[str]:
    """A fresh link to this visit's questionnaire, or None when the reminder should stay as it is."""
    if visit.business_id is None or not features.is_enabled(db, visit.business_id, FEATURE):
        return None
    answered = db.query(QuestionnaireResponse.id).filter(QuestionnaireResponse.visit_id == visit.id).first()
    if answered:
        return None
    # the link lives at least until the day after the visit, even when the reminder goes out early
    ttl = questionnaire_access.TOKEN_TTL
    if visit.date_start is not None:
        ttl = max(ttl, visit.date_start + timedelta(days=1) - utcnow())
    issued = questionnaire_access.issue_visit_token(db, visit, None, ttl=ttl)
    if not issued:
        return None
    raw = issued[0]
    return f"{settings.frontend_url.rstrip('/')}/questionnaire#token={quote(raw, safe='')}"


def line(language: str, link: str) -> str:
    return LINES.get(language, LINES["en"]).replace("{link}", link)
