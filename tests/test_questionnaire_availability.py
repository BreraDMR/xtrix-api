"""W76: staff can tell whether a visit has a questionnaire before issuing a link.

The template list is closed to plain staff (403), so the CRM used to show "Create link" on
every visit and let the api answer "no questionnaire". The availability check reads nothing
but the visit's own service binding, under the same visit access rule as the token itself.
"""
from app.db.models.questionnaire_access import QuestionnaireAccessToken
from tests.test_questionnaire_acceptance import _employee
from tests.test_questionnaires import FIELDS, _ok, _salon

TEMPLATES = "/businesses/me/questionnaires/"


def _availability(client, visit_id, headers):
    return client.get(f"/visits/{visit_id}/questionnaire-availability", headers=headers)


def test_staff_sees_whether_the_visit_has_a_questionnaire(client, db, make_user, headers_for):
    salon = _salon(client, make_user, headers_for, "Avail")
    visit_id = salon["visit"]["id"]
    staff = headers_for(_employee(client, db, salon, "AvailStaff"))
    assert client.get(TEMPLATES, headers=staff).status_code == 403

    for headers in (salon["headers"], staff):
        assert _ok(_availability(client, visit_id, headers), "none") == {"available": False, "version": None}

    template = _ok(client.post(TEMPLATES, json={"name": "Intake", "fields": FIELDS},
                               headers=salon["headers"]), "template")
    _ok(client.post(f"{TEMPLATES}{template['id']}/publish", json={"service_id": salon["service"]["id"]},
                    headers=salon["headers"]), "publish")
    for headers in (salon["headers"], staff):
        assert _ok(_availability(client, visit_id, headers), "bound") == {"available": True, "version": 1}

    # a check only: no link is issued by asking
    assert db.query(QuestionnaireAccessToken).filter(QuestionnaireAccessToken.visit_id == visit_id).count() == 0

    _ok(client.post(f"{TEMPLATES}{template['id']}/publish", json={"service_id": None},
                    headers=salon["headers"]), "unbind")
    assert _ok(_availability(client, visit_id, staff), "unbound") == {"available": False, "version": None}


def test_availability_keeps_the_visit_access_rule(client, db, make_user, headers_for):
    alpha = _salon(client, make_user, headers_for, "AvailAlpha")
    beta = _salon(client, make_user, headers_for, "AvailBeta")
    assert _availability(client, alpha["visit"]["id"], beta["headers"]).status_code == 403
    assert _availability(client, 999999, alpha["headers"]).status_code == 404
    assert client.get(f"/visits/{alpha['visit']['id']}/questionnaire-availability").status_code == 401
