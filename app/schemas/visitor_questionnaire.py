"""W45: the visit's questionnaire for the visitor app."""
from datetime import datetime

from pydantic import BaseModel


class VisitorQuestionnaireOut(BaseModel):
    # there is a form to fill in for this visit now
    available: bool
    # the visitor (or someone with the link) already sent it
    submitted: bool


class VisitorQuestionnaireLinkOut(BaseModel):
    url: str
    expires_at: datetime
