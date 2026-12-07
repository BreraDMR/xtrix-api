"""Owners of the salon (I0): co-owners with equal rights and one super owner.

Every owner works in the salon like its founder. Only the super owner (`businesses.owner_user_id`) adds and
removes owners, hands the super role over and pays. A co-owner is added by the e-mail of an existing owner
account: the shared salon appears among their salons, and becomes the one they work in if they had none.
"""
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import audit_service
from app.api.core.i18n import _
from app.db.models.business import Business
from app.db.models.business_owner import BusinessOwner
from app.db.models.user import User
from app.schemas.business import SalonOwnerAdd, SalonOwnerOut

router = APIRouter()

MAX_OWNERS = 10


def _salon(db: Session, current_user: User, locale: str, *, lock: bool = False) -> Business:
    """The salon the owner works in now; staff and clients have no say about owners."""
    if current_user.role != "business_owner" or not current_user.business_id:
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    query = db.query(Business).filter(Business.id == current_user.business_id, Business.deleted_at.is_(None))
    salon = (query.with_for_update() if lock else query).first()
    if salon is None:
        raise HTTPException(status_code=404, detail=_("business_not_found", locale))
    return salon


def _owner_ids(db: Session, salon: Business) -> list[int]:
    ids = [row[0] for row in db.query(BusinessOwner.user_id).filter(BusinessOwner.business_id == salon.id)]
    if salon.owner_user_id and salon.owner_user_id not in ids:
        # a salon from before the owners table keeps its recorded owner
        ids.append(salon.owner_user_id)
    return ids


def _super_only(salon: Business, current_user: User, locale: str) -> None:
    if salon.owner_user_id != current_user.id:
        raise HTTPException(status_code=403, detail=_("owner_super_only", locale))


def _listing(db: Session, salon: Business, current_user: User) -> List[SalonOwnerOut]:
    people = (db.query(User).filter(User.id.in_(_owner_ids(db, salon)), User.deleted_at.is_(None))
              .order_by(User.id).all())
    rows = [SalonOwnerOut(id=p.id, full_name=p.full_name, email=p.email, is_super=p.id == salon.owner_user_id,
                          is_me=p.id == current_user.id) for p in people]
    return sorted(rows, key=lambda row: (not row.is_super, row.id))


@router.get("", response_model=List[SalonOwnerOut], summary="Owners of the salon")
def list_owners(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    salon = _salon(db, current_user, locale)
    return _listing(db, salon, current_user)


@router.post("", response_model=List[SalonOwnerOut], status_code=201, summary="Add a co-owner")
def add_owner(
    body: SalonOwnerAdd,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    salon = _salon(db, current_user, locale, lock=True)
    _super_only(salon, current_user, locale)
    email = body.email.strip().lower()
    person = (db.query(User).filter(func.lower(User.email) == email, User.deleted_at.is_(None))
              .with_for_update().first())
    if person is None:
        raise HTTPException(status_code=404, detail=_("owner_account_not_found", locale))
    if person.role != "business_owner":
        raise HTTPException(status_code=409, detail=_("owner_role_not_allowed", locale))
    owners = _owner_ids(db, salon)
    if person.id in owners:
        raise HTTPException(status_code=409, detail=_("owner_already", locale))
    if len(owners) >= MAX_OWNERS:
        raise HTTPException(status_code=409, detail=_("owner_limit", locale))
    if salon.owner_user_id and not db.get(BusinessOwner, (salon.id, salon.owner_user_id)):
        db.add(BusinessOwner(business_id=salon.id, user_id=salon.owner_user_id))
    db.add(BusinessOwner(business_id=salon.id, user_id=person.id, added_by_id=current_user.id))
    if person.business_id is None:
        # nothing else to work in: the shared salon becomes theirs right away
        person.business_id = salon.id
    audit_service.record_event(db, action="business.owner_added", entity_type="business", entity_id=salon.id,
                               business_id=salon.id, changes={"owner_user_id": person.id}, actor=current_user)
    db.commit()
    return _listing(db, salon, current_user)


@router.delete("/{user_id}", status_code=204, summary="Remove a co-owner")
def remove_owner(
    user_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    salon = _salon(db, current_user, locale, lock=True)
    if user_id not in _owner_ids(db, salon):
        raise HTTPException(status_code=404, detail=_("owner_not_found", locale))
    _super_only(salon, current_user, locale)
    if user_id == salon.owner_user_id:
        raise HTTPException(status_code=409, detail=_("owner_super_stays", locale))
    db.query(BusinessOwner).filter(BusinessOwner.business_id == salon.id, BusinessOwner.user_id == user_id).delete()
    person = db.query(User).filter(User.id == user_id).with_for_update().first()
    if person is not None and person.business_id == salon.id:
        # they leave the salon: back to a salon of their own, if any
        other = (db.query(Business.id)
                 .filter(Business.deleted_at.is_(None), Business.id != salon.id,
                         (Business.owner_user_id == user_id)
                         | Business.id.in_(db.query(BusinessOwner.business_id).filter(BusinessOwner.user_id == user_id)))
                 .order_by(Business.id).first())
        person.business_id = other[0] if other else None
    audit_service.record_event(db, action="business.owner_removed", entity_type="business", entity_id=salon.id,
                               business_id=salon.id, changes={"owner_user_id": user_id}, actor=current_user)
    db.commit()
    return Response(status_code=204)


@router.post("/{user_id}/super", response_model=List[SalonOwnerOut], summary="Hand the super owner role over")
def hand_over_super(
    user_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    salon = _salon(db, current_user, locale, lock=True)
    if user_id not in _owner_ids(db, salon):
        raise HTTPException(status_code=404, detail=_("owner_not_found", locale))
    _super_only(salon, current_user, locale)
    if user_id == salon.owner_user_id:
        return _listing(db, salon, current_user)
    previous = salon.owner_user_id
    if previous and not db.get(BusinessOwner, (salon.id, previous)):
        db.add(BusinessOwner(business_id=salon.id, user_id=previous))
    salon.owner_user_id = user_id
    audit_service.record_event(db, action="business.super_owner_changed", entity_type="business",
                               entity_id=salon.id, business_id=salon.id,
                               changes={"owner_user_id": user_id, "previous_owner_user_id": previous},
                               actor=current_user)
    db.commit()
    return _listing(db, salon, current_user)

