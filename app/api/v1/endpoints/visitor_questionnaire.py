"""W45: the questionnaire of an upcoming visit, opened by the visitor from the app.

The visitor's grant decides which visit it is (the same projection as the history); the link is the same
one-visit token the staff can issue, to the same web form. Only for a planned visit still ahead, while the salon's
questionnaires are on, it has a form for the service and nothing was submitted yet.
"""
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Request
from sqlalchemy.orm import Session

from app.api import deps, visitor_deps
from app.api.core import features, questionnaire_access, visitor_history_views
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.i18n import _
from app.api.middleware.rate_limit import limiter
from app.api.private_routes import NoStoreRoute
from app.api.v1.endpoints.visitor_history import _require_same_session
from app.db.models.questionnaire_response import QuestionnaireResponse
from app.db.models.visit import Visit
from app.db.models.visitor_auth import VisitorSession
from app.schemas.visitor_questionnaire import VisitorQuestionnaireLinkOut, VisitorQuestionnaireOut

router = APIRouter(route_class=NoStoreRoute)


def _visit(db: Session, session: VisitorSession, raw: Optional[str], visit_id: int, locale: str) -> Visit:
    actor = (session.account_id, session.id)
    allowed = visitor_history_views.get_visit(db, actor[0], visit_id)
    _require_same_session(db, raw, actor, locale)
    visit = db.get(Visit, visit_id) if allowed is not None else None
    if visit is None or visit.deleted_at is not None or visit.business_id is None:
        raise HTTPException(status_code=404, detail=_("visitor_history_visit_unavailable", locale))
    return visit


def _state(db: Session, visit: Visit) -> VisitorQuestionnaireOut:
    submitted = db.query(QuestionnaireResponse.id).filter(QuestionnaireResponse.visit_id == visit.id).first() is not None
    open_visit = (visit.status or "planned") == "planned" and visit.date_start is not None and visit.date_start > utcnow()
    has_form = (features.is_enabled(db, visit.business_id, "questionnaires")
                and questionnaire_access.latest_version_for_service(db, visit.business_id, visit.service_id) is not None)
    return VisitorQuestionnaireOut(available=open_visit and has_form and not submitted, submitted=submitted)


@router.get("/visits/{visit_id}/questionnaire", response_model=VisitorQuestionnaireOut,
            summary="Is there a questionnaire to fill in for this visit (W45)")
@limiter.limit("60/minute")
def read_visit_questionnaire(request: Request, visit_id: int = Path(gt=0),
                             session: VisitorSession = Depends(visitor_deps.get_visitor_session),
                             x_visitor_token: Optional[str] = Header(default=None, alias="X-Visitor-Token"),
                             db: Session = Depends(deps.get_db), locale: str = Depends(deps.get_locale)):
    return _state(db, _visit(db, session, x_visitor_token, visit_id, locale))


@router.post("/visits/{visit_id}/questionnaire-link", response_model=VisitorQuestionnaireLinkOut,
             summary="A one-visit link to the visit's questionnaire (W45)")
@limiter.limit("20/minute")
def create_visit_questionnaire_link(request: Request, visit_id: int = Path(gt=0),
                                    session: VisitorSession = Depends(visitor_deps.get_visitor_session),
                                    x_visitor_token: Optional[str] = Header(default=None, alias="X-Visitor-Token"),
                                    db: Session = Depends(deps.get_db), locale: str = Depends(deps.get_locale)):
    visit = _visit(db, session, x_visitor_token, visit_id, locale)
    state = _state(db, visit)
    if state.submitted:
        raise HTTPException(status_code=409, detail={"code": "questionnaire_already_submitted",
                                                     "message": _("questionnaire_already_submitted", locale)})
    issued = questionnaire_access.issue_visit_token(db, visit, None) if state.available else None
    if issued is None:
        raise HTTPException(status_code=404, detail=_("questionnaire_not_available", locale))
    raw, token, _version = issued
    return VisitorQuestionnaireLinkOut(url=f"{settings.frontend_url.rstrip('/')}/questionnaire#token={quote(raw, safe='')}",
                                       expires_at=token.expires_at)
