"""LEGAL-03 (XT-647): which version of the legal texts an account accepted at sign-up, and when.

The operator publishes the texts and sets their versions in the settings; until then nothing is asked or stored
(decision XT-1193). Salon owners and solo specialists are controllers of their clients' data, so they accept the
terms together with the processing agreement; visitors accept the visitor terms. A version the client did not
send exactly is not accepted: the page must show the current one.
"""
from datetime import datetime
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.legal_acceptance import LegalAcceptance

CRM = ("terms", "dpa")
VISITOR = ("visitor_terms",)


def current() -> dict[str, Optional[str]]:
    return {
        "terms": settings.legal_terms_version.strip() or None,
        "dpa": settings.legal_dpa_version.strip() or None,
        "visitor_terms": settings.legal_visitor_terms_version.strip() or None,
    }


def urls() -> dict[str, Optional[str]]:
    """The page of every published text (XT-1195); none for a text that is not published."""
    pages = {"terms": settings.legal_terms_url, "dpa": settings.legal_dpa_url,
             "visitor_terms": settings.legal_visitor_terms_url}
    versions = current()
    return {document: (page.strip() or None) if versions[document] else None for document, page in pages.items()}


def check(accepted: Optional[dict[str, str]], documents: tuple[str, ...]) -> dict[str, str]:
    """The versions this sign-up accepts; 422 when one of the published ones is missing or outdated."""
    published = current()
    need = {document: published[document] for document in documents if published[document]}
    given = accepted or {}
    if any(given.get(document) != version for document, version in need.items()):
        raise HTTPException(status_code=422, detail={"code": "legal_acceptance_required", "versions": need})
    return need


def record(db: Session, accepted: dict[str, str], *, user_id: Optional[int] = None,
           visitor_account_id: Optional[int] = None, now: Optional[datetime] = None) -> None:
    """Journal what check() let through; the caller commits."""
    for document, version in accepted.items():
        db.add(LegalAcceptance(user_id=user_id, visitor_account_id=visitor_account_id, document=document,
                               version=version, accepted_at=now or utcnow()))
