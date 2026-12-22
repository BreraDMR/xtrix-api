"""R12: the owner's own way out - export everything, ask to delete the salon, change one's mind."""
import stripe
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import salon_exit
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.middleware.rate_limit import EXPORT_LIMIT, limiter
from app.db.models.business import Business
from app.db.models.business_owner import BusinessOwner
from app.db.models.user import User
from app.schemas.business import BusinessOut

router = APIRouter()


class DeletionRequestIn(BaseModel):
    confirm_name: str = Field(..., max_length=300, description="The salon's name, typed by the owner")


def _salon(db: Session, user: User, locale: str) -> Business:
    business = db.get(Business, user.business_id) if user.business_id else None
    if user.role != "business_owner" or business is None or business.deleted_at is not None:
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    co_owner = db.query(BusinessOwner.user_id).filter(BusinessOwner.business_id == business.id,
                                                 BusinessOwner.user_id == user.id).first()
    if business.owner_user_id not in (None, user.id) and co_owner is None:
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return business


def _founder(db: Session, user: User, locale: str) -> Business:
    """Co-owners work in the salon; only the owner who made it can delete it."""
    business = _salon(db, user, locale)
    if business.owner_user_id not in (None, user.id):
        raise HTTPException(status_code=403, detail=_("salon_deletion_founder_only", locale))
    return business


@router.get("/export", summary="Download everything the salon has, one CSV per table in a zip")
@limiter.limit(EXPORT_LIMIT)
def export_salon(
    request: Request,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business = _salon(db, current_user, locale)
    archive = salon_exit.export_zip(db, business.id)
    name = f"xtrix-salon-{business.id}-{utcnow():%Y%m%d}.zip"

    def chunks():
        try:
            while block := archive.read(1024 * 1024):
                yield block
        finally:
            archive.close()

    return StreamingResponse(chunks(), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/deletion", response_model=BusinessOut, summary="Ask to delete the salon in 90 days")
def request_salon_deletion(
    body: DeletionRequestIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business = _founder(db, current_user, locale)
    if body.confirm_name.strip().casefold() != (business.name or "").strip().casefold():
        raise HTTPException(status_code=422, detail={"code": "salon_name_mismatch",
                                                     "message": _("salon_name_mismatch", locale)})
    try:
        return salon_exit.request_deletion(db, business, current_user.id)
    except stripe.StripeError:
        db.rollback()
        raise HTTPException(status_code=503, detail="Stripe is temporarily unavailable") from None


@router.delete("/deletion", response_model=BusinessOut, summary="Keep the salon after all")
def cancel_salon_deletion(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    return salon_exit.cancel_deletion(db, _founder(db, current_user, locale))
