"""LEGAL-03 (XT-647): the versions of the published legal texts a sign-up page asks to accept."""
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.core import legal_terms

router = APIRouter()


class LegalVersionsOut(BaseModel):
    terms: Optional[str] = Field(None, description="Terms of use for salons and specialists; null = not published")
    dpa: Optional[str] = Field(None, description="Data processing agreement, accepted with the terms")
    visitor_terms: Optional[str] = Field(None, description="Terms of the visitor account")


@router.get("", response_model=LegalVersionsOut, summary="Versions of the legal texts to accept at sign-up")
def legal_versions() -> LegalVersionsOut:
    return LegalVersionsOut(**legal_terms.current())
