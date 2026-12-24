"""Referrals (I6b): who brought a client to the salon; the reward itself is paid on the friend's first visit."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import referrals
from app.api.core.i18n import _
from app.api.core.section_access import section_editor
from app.api.core.permissions import check_client_access, require_business_id
from app.db.models.user import User
from app.schemas.datetimes import UtcDatetime

router = APIRouter()
STAFF = deps.role_required("admin", "business_owner", "specialist", "employee")


class ReferrerIn(BaseModel):
    referred_by_client_id: Optional[int] = None


class ReferralClient(BaseModel):
    id: int
    full_name: str


class ReferralFriend(ReferralClient):
    rewarded_at: Optional[UtcDatetime] = None


class ReferralsOut(BaseModel):
    referred_by: Optional[ReferralClient] = None
    friends: list[ReferralFriend]


def _own(db: Session, user: User, client_id: int, locale: str) -> None:
    if not check_client_access(db, user, client_id):
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))


@router.get("/{client_id}", response_model=ReferralsOut, summary="Who brought the client and whom they brought")
def get_referrals(client_id: int, db: Session = Depends(deps.get_db), current_user: User = Depends(STAFF),
                  locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    _own(db, current_user, client_id, locale)
    return referrals.view(db, business_id, client_id)


@router.put("/{client_id}", response_model=ReferralsOut, summary="Note who brought the client (null clears it)",
            dependencies=[Depends(section_editor("clients"))])
def set_referrer(client_id: int, payload: ReferrerIn, db: Session = Depends(deps.get_db),
                 current_user: User = Depends(STAFF), locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    _own(db, current_user, client_id, locale)
    if payload.referred_by_client_id is not None:
        _own(db, current_user, payload.referred_by_client_id, locale)
    return referrals.set_referrer(db, business_id, client_id, payload.referred_by_client_id, locale)
