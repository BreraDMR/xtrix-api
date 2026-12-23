"""W34: a questionnaire is sent only with the explicit health-data consent ticked.

GDPR art. 9(2)(a): the salon's basis for health answers is explicit consent for this
purpose. The journal keeps the fact and the wording version, never the answers.
"""
from app.api.core.questionnaire_consent import QUESTIONNAIRE_CONSENT_VERSION
from app.db.models.business_audit_event import BusinessAuditEvent
from app.db.models.questionnaire_response import QuestionnaireResponse
from tests.test_questionnaires import ANSWERS, _guest, _ok, _published_token, _salon

URL = "/public/questionnaires/answers"


def test_form_names_the_consent_wording_version(client, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "ConsentForm")
    issued = _published_token(client, salon)
    form = _ok(client.get("/public/questionnaires", headers=_guest(issued["token"])), "form")
    assert form["consent_version"] == QUESTIONNAIRE_CONSENT_VERSION


def test_answers_without_consent_are_refused_and_not_stored(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "ConsentMissing")
    guest = _guest(_published_token(client, salon)["token"])

    for extra in ({}, {"health_consent": False}):
        response = client.post(URL, json={"answers": ANSWERS, **extra}, headers=guest)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["detail"]["code"] == "questionnaire_consent_required"

    assert db.query(QuestionnaireResponse).filter_by(visit_id=salon["visit"]["id"]).count() == 0
    assert db.query(BusinessAuditEvent).filter(
        BusinessAuditEvent.business_id == salon["business"]["id"],
        BusinessAuditEvent.action == "questionnaire.submitted",
    ).count() == 0


def test_consent_and_its_version_go_to_the_journal(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "ConsentGiven")
    guest = _guest(_published_token(client, salon)["token"])

    _ok(client.post(URL, json={"answers": ANSWERS, "health_consent": True}, headers=guest), "submit")

    event = db.query(BusinessAuditEvent).filter(
        BusinessAuditEvent.business_id == salon["business"]["id"],
        BusinessAuditEvent.action == "questionnaire.submitted",
    ).one()
    changes = event.changes
    assert changes["health_consent"] is True
    assert changes["consent_version"] == QUESTIONNAIRE_CONSENT_VERSION
    assert "headache" not in str(changes)
