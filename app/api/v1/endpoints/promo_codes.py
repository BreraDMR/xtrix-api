"""Salon promo codes (I6a): the owner (or a role with "campaigns", W57) makes and switches them, staff apply them
to a visit at payment."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import promo_codes
from app.api.core.i18n import _
from app.api.core.section_access import owner_or_section
from app.api.core.permissions import check_client_access, check_visit_access, require_business_id
from app.api.crud import crud_visit
from app.db.models.user import User
from app.schemas.promo_code import PromoCodeApplied, PromoCodeApply, PromoCodeCreate, PromoCodeOut, PromoCodeUpdate

router = APIRouter()
# making and switching codes: the owner's, or a role's "campaigns" - "view" lists them (W57); like the rest of
# loyalty (`loyalty.py`), only for roles that see the money
OWNER = owner_or_section("campaigns", "edit", ("money", "view"))
READER = owner_or_section("campaigns", "view", ("money", "view"))
STAFF = deps.role_required("admin", "business_owner", "specialist", "employee")


@router.get("", response_model=list[PromoCodeOut], summary="The salon's promo codes with their uses")
def list_codes(db: Session = Depends(deps.get_db), current_user: User = Depends(READER),
               locale: str = Depends(deps.get_locale)):
    return promo_codes.list_codes(db, require_business_id(current_user, db, locale))


@router.post("", response_model=PromoCodeOut, status_code=201, summary="Make a promo code")
def create_code(payload: PromoCodeCreate, db: Session = Depends(deps.get_db), current_user: User = Depends(OWNER),
                locale: str = Depends(deps.get_locale)):
    return promo_codes.create(db, require_business_id(current_user, db, locale), current_user.id, payload, locale)


@router.patch("/{code_id}", response_model=PromoCodeOut, summary="Switch a code off or change its end and limit")
def update_code(code_id: int, payload: PromoCodeUpdate, db: Session = Depends(deps.get_db),
                current_user: User = Depends(OWNER), locale: str = Depends(deps.get_locale)):
    return promo_codes.update(db, require_business_id(current_user, db, locale), code_id, payload, locale)


@router.post("/apply", response_model=PromoCodeApplied, summary="Take a code's discount off a visit")
def apply_code(payload: PromoCodeApply, db: Session = Depends(deps.get_db), current_user: User = Depends(STAFF),
               locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    visit = crud_visit.get_visit(db, payload.visit_id)
    # someone else's visit or client looks the same as a missing one
    if (visit is None or visit.business_id != business_id or visit.client_id != payload.client_id
            or not check_visit_access(db, current_user, visit) or not check_client_access(db, current_user, payload.client_id)):
        raise HTTPException(status_code=404, detail=_("visit_not_found", locale))
    return promo_codes.apply(db, business_id, payload.client_id, visit.id, payload.code, locale)
