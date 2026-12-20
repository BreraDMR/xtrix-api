"""Review requests after a visit (D9): the client's page behind the email link, the owner's list."""
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import visit_reviews
from app.api.core.notification_access import notification_business_id
from app.api.middleware.rate_limit import PUBLIC_BOOKING_MANAGE_ACTION_LIMIT, PUBLIC_BOOKING_MANAGE_LIMIT, limiter
from app.db.models.user import User
from app.schemas.visit_review import PublicReviewIn, PublicReviewOut, SalonReviewOut

router = APIRouter()
staff_router = APIRouter()


@router.get("", response_model=PublicReviewOut, summary="The visit a review link is about")
@limiter.limit(PUBLIC_BOOKING_MANAGE_LIMIT)
def review_page(
    request: Request,
    token: str = Query(..., min_length=8, max_length=500),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    return visit_reviews.public_view(db, visit_reviews.by_token(db, token, locale))


@router.post("", response_model=PublicReviewOut, summary="Rate the visit (can be changed while the link works)")
@limiter.limit(PUBLIC_BOOKING_MANAGE_ACTION_LIMIT)
def answer_review(
    request: Request,
    payload: PublicReviewIn,
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    review = visit_reviews.by_token(db, payload.token, locale)
    visit_reviews.answer(db, review, payload.rating, payload.comment, locale)
    return visit_reviews.public_view(db, review)


@staff_router.get("", response_model=list[SalonReviewOut], summary="Clients' ratings of their visits, newest first")
def salon_reviews(
    low: bool = Query(False, description="Only ratings of 3 or less"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    # the owner's, like the notification settings that turn the requests on
    business_id = notification_business_id(db, current_user, locale)
    return visit_reviews.salon_list(db, business_id, low=low)
