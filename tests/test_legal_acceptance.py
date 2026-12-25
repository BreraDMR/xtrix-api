"""LEGAL-03 (XT-647): sign-up keeps which version of the terms the account accepted, and when.

Until the operator publishes the texts (versions in the settings) nothing is asked or stored (decision XT-1193).
Salon owners and solo specialists accept the terms and the processing agreement, visitors their own terms.
"""
import pytest

from app.api.core.config import settings
from app.db.models.legal_acceptance import LegalAcceptance
from app.db.models.user import User
from app.db.models.visitor_account import VisitorAccount
from tests import test_google_login as crm_google
from tests import test_visitor_google_api as visitor_google
from tests.test_visitor_registration_api import PASSWORD, issue

google_setup = crm_google.google_setup
signed = visitor_google.signed
visitor_origin = visitor_google.visitor_origin
CRM = {"terms": "2027-01-15", "dpa": "2027-01-15"}
OWNER = {"full_name": "Terms Owner", "email": "terms.owner@example.com", "password": "Safe!Owner-57-Pass",
         "role": "business_owner"}


@pytest.fixture
def published(monkeypatch):
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "legal_terms_version", CRM["terms"])
    monkeypatch.setattr(settings, "legal_dpa_version", CRM["dpa"])
    monkeypatch.setattr(settings, "legal_visitor_terms_version", "2027-01-16")


def _accepted(db, **subject):
    db.expire_all()
    return {(row.document, row.version) for row in db.query(LegalAcceptance).filter_by(**subject)}


def test_nothing_is_asked_or_kept_until_the_texts_are_published(client, db, monkeypatch):
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    assert client.get("/public/legal").json() == {"terms": None, "dpa": None, "visitor_terms": None,
                                                  "urls": {"terms": None, "dpa": None, "visitor_terms": None}}
    assert client.post("/users/", json=OWNER).status_code == 200
    assert db.query(LegalAcceptance).count() == 0


def test_crm_sign_up_must_accept_the_current_terms_and_dpa(client, db, published):
    assert client.get("/public/legal").json() == {**CRM, "visitor_terms": "2027-01-16",
                                                  "urls": {"terms": None, "dpa": None, "visitor_terms": None}}
    missing = client.post("/users/", json=OWNER)
    assert missing.status_code == 422, missing.text
    assert missing.json()["error"]["detail"] == {"code": "legal_acceptance_required", "versions": CRM}
    old = client.post("/users/", json={**OWNER, "accepted_legal_versions": {**CRM, "dpa": "2026-12-01"}})
    assert old.status_code == 422
    assert db.query(User).filter_by(email=OWNER["email"]).count() == 0
    made = client.post("/users/", json={**OWNER, "accepted_legal_versions": CRM})
    assert made.status_code == 200, made.text
    assert _accepted(db, user_id=made.json()["id"]) == {("terms", "2027-01-15"), ("dpa", "2027-01-15")}


def test_google_sign_up_accepts_them_too_and_a_returning_user_is_not_asked(client, db, monkeypatch, google_setup,
                                                                          published):
    monkeypatch.setattr(settings, "pilot_mode_enabled", True)
    assert crm_google.sign_in(client, monkeypatch).status_code == 422
    created = crm_google.sign_in(client, monkeypatch, accepted_legal_versions=CRM)
    assert created.status_code == 200, created.text
    user = db.query(User).filter_by(email="invited@example.com").one()
    assert _accepted(db, user_id=user.id) == {("terms", "2027-01-15"), ("dpa", "2027-01-15")}
    assert crm_google.sign_in(client, monkeypatch).status_code == 200


def test_visitor_registration_accepts_the_visitor_terms(client, db, published):
    token, _ = issue(db)
    url = "/visitor/auth/register/complete"
    assert client.post(url, json={"token": token, "new_password": PASSWORD}).status_code == 422
    done = client.post(url, json={"token": token, "new_password": PASSWORD,
                                  "accepted_legal_versions": {"visitor_terms": "2027-01-16"}})
    assert done.status_code == 201, done.text
    account = db.query(VisitorAccount).one()
    assert _accepted(db, visitor_account_id=account.id) == {("visitor_terms", "2027-01-16")}


def test_visitor_google_sign_up_accepts_the_visitor_terms(client, db, signed, published):
    url, origin = visitor_google.BASE + "/login", {"Origin": visitor_google.ORIGIN}
    raw = visitor_google.nonce(client)
    assert client.post(url, json=visitor_google.body(signed, raw), headers=origin).status_code == 422
    raw = visitor_google.nonce(client)
    done = client.post(url, headers=origin, json={**visitor_google.body(signed, raw),
                                                  "accepted_legal_versions": {"visitor_terms": "2027-01-16"}})
    assert done.status_code == 200, done.text
    account = db.query(VisitorAccount).one()
    assert _accepted(db, visitor_account_id=account.id) == {("visitor_terms", "2027-01-16")}
