"""W45: the visitor opens the questionnaire of an upcoming visit from the app.

Until now only the salon's staff could issue a questionnaire link. A visitor with a grant for the visit sees whether
the visit has a questionnaire to fill in and gets a one-visit link to the same web form (W34 consent and all) - only
for a planned visit still ahead, while the salon's questionnaires are on and nothing was submitted yet. Someone
else's visit is the same 404 as a missing one.
"""
from datetime import timedelta
from urllib.parse import unquote

import pytest

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.questionnaire_access import _hash
from app.db.models.business_feature import BusinessFeature
from app.db.models.questionnaire import QuestionnaireTemplate, QuestionnaireVersion
from app.db.models.questionnaire_access import QuestionnaireAccessToken
from app.db.models.questionnaire_response import QuestionnaireResponse
from app.db.models.service import Service
from app.db.models.visit import Visit
from tests import test_visitor_history as base
from tests.test_visitor_history_api import access, private

world = base.world
FIELDS = [{"id": "allergy", "type": "text", "label": "Allergies", "required": False}]


@pytest.fixture
def form_world(db, world, monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "https://app.xtrix.example")
    service = Service(name="Peeling", specialist_id=world["staff_a"], business_id=world["a"], duration_minutes=45,
                      is_active=True)
    db.add(service)
    db.flush()
    for key, days in (("a1", 2), ("a_other", 3)):
        visit = db.get(Visit, world[key])
        visit.service_id, visit.date_start = service.id, utcnow() + timedelta(days=days)
        visit.date_end = visit.date_start + timedelta(minutes=45)
    db.get(Visit, world["a2"]).service_id = service.id
    template = QuestionnaireTemplate(business_id=world["a"], service_id=service.id, name="Before peeling", draft_fields=FIELDS)
    db.add(template)
    db.flush()
    db.add(QuestionnaireVersion(template_id=template.id, version=1, name="Before peeling", fields=FIELDS))
    db.commit()
    world["service"] = service.id
    return world


def _get(client, headers, visit_id):
    return client.get(f"/visitor/visits/{visit_id}/questionnaire", headers=headers)


def _link(client, headers, visit_id):
    return client.post(f"/visitor/visits/{visit_id}/questionnaire-link", headers=headers)


def test_the_visitor_gets_a_link_to_the_questionnaire_of_an_upcoming_visit(client, db, form_world):
    headers, *_ = access(db, form_world)
    base.grant(db, form_world)
    db.commit()
    state = _get(client, headers, form_world["a1"])
    private(state, 200)
    assert state.json() == {"available": True, "submitted": False}
    link = _link(client, headers, form_world["a1"])
    private(link, 200)
    url = link.json()["url"]
    assert url.startswith("https://app.xtrix.example/questionnaire#token=")
    token = db.query(QuestionnaireAccessToken).filter_by(token_hash=_hash(unquote(url.split("#token=", 1)[1]))).one()
    assert token.visit_id == form_world["a1"] and token.created_by_id is None


def test_nothing_to_fill_in_after_the_visit_or_once_submitted(client, db, form_world):
    headers, *_ = access(db, form_world)
    base.grant(db, form_world)
    db.commit()
    assert _get(client, headers, form_world["a2"]).json() == {"available": False, "submitted": False}
    assert _link(client, headers, form_world["a2"]).status_code == 404
    version = db.query(QuestionnaireVersion).one()
    db.add(QuestionnaireResponse(business_id=form_world["a"], visit_id=form_world["a1"], version_id=version.id,
                                 answers={"allergy": "none"}, request_hash="x" * 64))
    db.commit()
    assert _get(client, headers, form_world["a1"]).json() == {"available": False, "submitted": True}
    refused = _link(client, headers, form_world["a1"])
    assert refused.status_code == 409 and refused.json()["error"]["detail"]["code"] == "questionnaire_already_submitted"


def test_switched_off_questionnaires_or_no_form_offer_nothing(client, db, form_world):
    headers, *_ = access(db, form_world)
    base.grant(db, form_world)
    db.add(BusinessFeature(business_id=form_world["a"], key="questionnaires", enabled=False, config={}))
    db.commit()
    assert _get(client, headers, form_world["a1"]).json() == {"available": False, "submitted": False}
    assert _link(client, headers, form_world["a1"]).status_code == 404


def test_someone_elses_visit_is_just_missing(client, db, form_world):
    headers, *_ = access(db, form_world)
    base.grant(db, form_world, visit=form_world["a1"])
    db.commit()
    for key in ("a_other", "b1"):
        assert _get(client, headers, form_world[key]).status_code == 404
        assert _link(client, headers, form_world[key]).status_code == 404
    assert db.query(QuestionnaireAccessToken).count() == 0
