"""W46: the visitor rates a completed visit from the cabinet or the app.

The visitor's grant decides which visit it is (the same projection as the history). The rating is the same D9 row
the email link answers: one per visit, a low rating mails the owner once, and a visit rated here gets no email
request later. Open while the salon collects ratings (the `reviews` feature and the review requests switch) and for
30 days after the visit; a rating given stays visible after that.
"""
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api import deps, visitor_deps
from app.api.core import features, notification_preferences, visit_reviews, visitor_history_views
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.middleware.rate_limit import PUBLIC_BOOKING_MANAGE_ACTION_LIMIT, limiter
from app.api.private_routes import NoStoreRoute
from app.api.v1.endpoints.visitor_history import _require_same_session
from app.db.models.business import Business
from app.db.models.visit import Visit
from app.db.models.visit_review import VisitReview
from app.db.models.visitor_auth import VisitorSession
from app.schemas.visitor_review import VisitorReviewIn, VisitorReviewOut

router = APIRouter(route_class=NoStoreRoute)
RATE_FOR = timedelta(days=30)


def _visit(db: Session, session: VisitorSession, raw: Optional[str], visit_id: int, locale: str) -> Visit:
    actor = (session.account_id, session.id)
    allowed = visitor_history_views.get_visit(db, actor[0], visit_id)
    _require_same_session(db, raw, actor, locale)
    visit = db.get(Visit, visit_id) if allowed is not None else None
    if visit is None or visit.deleted_at is not None or visit.business_id is None or visit.client_id is None:
        raise HTTPException(status_code=404, detail=_("visitor_history_visit_unavailable", locale))
    return visit


def _open(db: Session, visit: Visit) -> bool:
    ended = visit.date_end or visit.date_start
    if visit.status != "completed" or ended is None or ended < utcnow() - RATE_FOR:
        return False
    business = db.get(Business, visit.business_id)
    if business is None or business.deleted_at is not None or not features.is_enabled(db, visit.business_id, "reviews"):
        return False
    row = notification_preferences.get_settings(db, visit.business_id)
    return bool(row is not None and getattr(row, visit_reviews.SWITCH))


def _state(db: Session, visit: Visit, review: Optional[VisitReview]) -> VisitorReviewOut:
    available = _open(db, visit)
    answered = review is not None and review.answered_at is not None
    return VisitorReviewOut(available=available, rating=review.rating if answered else None,
                            comment=review.comment if answered else None,
                            google_review_url=visit_reviews.google_link(db, visit.business_id) if available else None)


def _review(db: Session, visit: Visit) -> Optional[VisitReview]:
    return db.query(VisitReview).filter(VisitReview.visit_id == visit.id).first()


@router.get("/visits/{visit_id}/review", response_model=VisitorReviewOut,
            summary="The visitor's rating of a completed visit and whether it can be given now (W46)")
@limiter.limit("60/minute")
def read_visit_review(request: Request, visit_id: int = Path(gt=0),
                      session: VisitorSession = Depends(visitor_deps.get_visitor_session),
                      x_visitor_token: Optional[str] = Header(default=None, alias="X-Visitor-Token"),
                      db: Session = Depends(deps.get_db), locale: str = Depends(deps.get_locale)):
    visit = _visit(db, session, x_visitor_token, visit_id, locale)
    return _state(db, visit, _review(db, visit))


@router.put("/visits/{visit_id}/review", response_model=VisitorReviewOut,
            summary="Rate a completed visit 1-5, or change the rating (W46)")
@limiter.limit(PUBLIC_BOOKING_MANAGE_ACTION_LIMIT)
def rate_visit(request: Request, payload: VisitorReviewIn, visit_id: int = Path(gt=0),
               session: VisitorSession = Depends(visitor_deps.get_visitor_session),
               x_visitor_token: Optional[str] = Header(default=None, alias="X-Visitor-Token"),
               db: Session = Depends(deps.get_db), locale: str = Depends(deps.get_locale)):
    visit = _visit(db, session, x_visitor_token, visit_id, locale)
    if not _open(db, visit):
        raise HTTPException(status_code=409, detail={"code": "visitor_review_unavailable",
                                                     "message": _("visitor_review_unavailable", locale)})
    review = _review(db, visit)
    if review is None:
        review = VisitReview(business_id=visit.business_id, client_id=visit.client_id, visit_id=visit.id,
                             created_at=utcnow())
        db.add(review)
        try:
            db.flush()
        except IntegrityError:
            # a second tap or the email link created it a moment ago
            db.rollback()
            review = _review(db, visit)
    visit_reviews.answer(db, review, payload.rating, payload.comment, locale)
    return _state(db, visit, review)
