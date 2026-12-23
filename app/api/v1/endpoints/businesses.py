from datetime import datetime
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from app.api import deps
from app.api.core.i18n import _
from app.api.core.pagination import MAX_OFFSET
from app.api.crud import crud_business
from app.db.models.user import User
from app.api.private_routes import NoStoreRoute
from app.schemas.business import (BusinessCreate, BusinessOut, BusinessUpdate, NOSHOW_RULE_FIELDS, OwnedSalonOut,
                                  SharedClientOut)
from app.schemas.limits import Currency
router = APIRouter()
legacy_router = APIRouter(route_class=NoStoreRoute)
# the country of a currency used by one country; EUR and USD say nothing about the place
CURRENCY_TIMEZONES = {"CZK": "Europe/Prague", "PLN": "Europe/Warsaw", "HUF": "Europe/Budapest", "UAH": "Europe/Kyiv",
                      "GBP": "Europe/London", "CHF": "Europe/Zurich", "RON": "Europe/Bucharest", "BGN": "Europe/Sofia",
                      "DKK": "Europe/Copenhagen", "SEK": "Europe/Stockholm", "NOK": "Europe/Oslo",
                      "VND": "Asia/Ho_Chi_Minh"}


def _default_timezone(db: Session, user: User, currency: str) -> str:
    """A salon created without a zone (R3): the zone of the owner's current salon, else the currency's country,
    else UTC."""
    from app.api.core.permissions import get_user_business_id
    from app.db.models.business import Business
    current = get_user_business_id(user, db)
    zone = db.query(Business.timezone).filter(Business.id == current).scalar() if current else None
    if zone and zone != "UTC":
        return zone
    return CURRENCY_TIMEZONES.get((currency or "").upper(), "UTC")


@router.post("/", response_model=BusinessOut, summary="Create business")
def create_business(
    business: BusinessCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    if current_user.role not in ["admin", "business_owner"]:
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if current_user.business_id and current_user.role != "business_owner":
        # owners may open more salons (N3); the new one becomes the salon they work in
        raise HTTPException(
            status_code=400,
            detail=_("user_already_has_business", locale)
        )
    if "specialist_type" not in business.model_fields_set:
        from app.db.models.specialist_type import category_value
        # the owner already said what they do at signup, no need to ask twice
        if category_value(current_user.specialist_type):
            business.specialist_type = current_user.specialist_type
    if not business.timezone:
        business.timezone = _default_timezone(db, current_user, business.currency)
    new_business = crud_business.create_business(db=db, business_in=business)
    if current_user.role == "business_owner":
        new_business.owner_user_id = current_user.id
        # the founder is the first owner and the super owner (I0)
        from app.db.models.business_owner import BusinessOwner
        db.add(BusinessOwner(business_id=new_business.id, user_id=current_user.id))
    current_user.business_id = new_business.id
    db.add(current_user)
    db.commit()
    db.refresh(current_user)
    return BusinessOut.model_validate(new_business)
@router.get("/", response_model=List[BusinessOut], summary="List businesses")
def list_businesses(
    search: Optional[str] = None,
    skip: int = Query(0, ge=0, le=MAX_OFFSET),
    limit: int = Query(100, ge=1, le=100),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    # there is no public catalog (yet) - anonymous callers used to get every business on the
    # platform with phones and e-mails. Admins see all, everyone else just their own.
    from app.db.models.business import Business
    if current_user.role == "admin":
        query = db.query(Business).filter(Business.deleted_at.is_(None))
        if search:
            query = query.filter(Business.name.ilike(f"%{search}%"))
        businesses = query.offset(skip).limit(limit).all()
    elif current_user.business_id:
        business = crud_business.get_business(db=db, business_id=current_user.business_id)
        businesses = [business] if business else []
    else:
        businesses = []
    return [BusinessOut.model_validate(b) for b in businesses]
def _owned_salons(db: Session, current_user: User):
    from app.db.models.business import Business
    from sqlalchemy import or_, select
    if current_user.role != "business_owner":
        return []
    from app.db.models.business_owner import BusinessOwner
    co_owned = select(BusinessOwner.business_id).where(BusinessOwner.user_id == current_user.id)
    return (db.query(Business)
            .filter(Business.deleted_at.is_(None),
                    or_(Business.owner_user_id == current_user.id, Business.id == current_user.business_id,
                        Business.id.in_(co_owned)))
            .order_by(Business.id).all())


@router.get("/mine", response_model=List[OwnedSalonOut], summary="Salons of the owner")
def list_my_salons(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
):
    """The owner's salons; `active` is the one they work in now (everything else in the CRM is about it)."""
    return [OwnedSalonOut(id=b.id, name=b.name, active=b.id == current_user.business_id)
            for b in _owned_salons(db, current_user)]


@router.post("/{business_id}/activate", response_model=BusinessOut, summary="Work in another salon of the owner")
def activate_salon(
    business_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    if current_user.role != "business_owner":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    salon = next((b for b in _owned_salons(db, current_user) if b.id == business_id), None)
    if salon is None:
        raise HTTPException(status_code=404, detail=_("business_not_found", locale))
    # staff keep their own salon (employees.business_id), only the owner's view moves
    current_user.business_id = salon.id
    db.add(current_user)
    db.commit()
    return BusinessOut.model_validate(salon)


def _sharing_salons(db: Session, current_user: User, locale: str) -> list:
    """The owner's other salons whose client cards this one may use: both sides must share."""
    if current_user.role != "business_owner":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    salons = _owned_salons(db, current_user)
    here = next((b for b in salons if b.id == current_user.business_id), None)
    if here is None or not here.share_clients:
        return []
    return [b for b in salons if b.id != here.id and b.share_clients]


def _shared_clients_query(db: Session, current_user: User, locale: str):
    from app.db.models.client import Client
    from app.db.models.client_business_relation import ClientBusinessRelation
    from app.db.models.business import Business
    others = [b.id for b in _sharing_salons(db, current_user, locale)]
    if not others:
        return None
    here = db.query(ClientBusinessRelation.client_id).filter(
        ClientBusinessRelation.business_id == current_user.business_id)
    return (db.query(Client, Business.name)
            .join(ClientBusinessRelation, ClientBusinessRelation.client_id == Client.id)
            .join(Business, Business.id == ClientBusinessRelation.business_id)
            .filter(ClientBusinessRelation.business_id.in_(others), Client.id.notin_(here)))


@router.get("/me/shared-clients", response_model=List[SharedClientOut], summary="Clients of the owner's other salons")
def search_shared_clients(
    search: str = Query("", max_length=100),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Cards from the owner's other salons, when this salon and that one both share; not yet in this salon."""
    from sqlalchemy import or_
    from app.db.models.client import Client
    query = _shared_clients_query(db, current_user, locale)
    if query is None:
        return []
    term = search.strip()
    if term:
        pattern = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.filter(or_(Client.full_name.ilike(pattern, escape="\\"),
                                 Client.contact_phone.ilike(pattern, escape="\\"),
                                 Client.contact_email.ilike(pattern, escape="\\")))
    rows = query.order_by(Client.full_name, Client.id).limit(20).all()
    seen, out = set(), []
    for client, salon_name in rows:
        if client.id in seen:
            continue
        seen.add(client.id)
        out.append(SharedClientOut(id=client.id, full_name=client.full_name, contact_phone=client.contact_phone,
                                   contact_email=client.contact_email, salon_name=salon_name))
    return out


@router.post("/me/shared-clients/{client_id}", status_code=204, summary="Bring a shared client into this salon")
def link_shared_client(
    client_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Adds the card to this salon; visits, notes, loyalty and consents of the other salon stay there."""
    from fastapi import Response
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from app.api.core.subscription_access import enforce_business_access
    from app.db.models.client import Client
    from app.db.models.client_business_relation import ClientBusinessRelation
    if current_user.role != "business_owner":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    already = db.query(ClientBusinessRelation.id).filter(
        ClientBusinessRelation.client_id == client_id,
        ClientBusinessRelation.business_id == current_user.business_id).first()
    if already is None:
        query = _shared_clients_query(db, current_user, locale)
        if query is None or query.filter(Client.id == client_id).first() is None:
            raise HTTPException(status_code=404, detail=_("client_not_found", locale))
        enforce_business_access(db, current_user.business_id)
        db.execute(pg_insert(ClientBusinessRelation)
                   .values(client_id=client_id, business_id=current_user.business_id, loyalty_points=0.0,
                           loyalty_cashback=0.0)
                   .on_conflict_do_nothing(constraint="uq_client_business"))
        db.commit()
    return Response(status_code=204)


@router.get("/me", response_model=BusinessOut, summary="Get my business")
def get_my_business(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    if not current_user.business_id:
        raise HTTPException(
            status_code=404,
            detail=_("business_not_found", locale)
        )
    business = crud_business.get_business(db=db, business_id=current_user.business_id)
    if not business:
        raise HTTPException(
            status_code=404,
            detail=_("business_not_found", locale)
        )
    return BusinessOut.model_validate(business)
class LegacyVisitCurrencyOut(BaseModel):
    unknown_visits: int
    first_visit_at: Optional[datetime] = None
    last_visit_at: Optional[datetime] = None
    business_currency: Optional[str] = None


class LegacyVisitCurrencyConfirmIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    currency: Currency
    expected_count: int = Field(ge=0, strict=True)


class LegacyVisitCurrencyConfirmOut(BaseModel):
    currency: str
    updated_visits: int


def _owner_business_id(current_user: User, locale: str) -> int:
    # only the owner states what their history was; staff and platform admins don't
    if current_user.role != "business_owner":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if not current_user.business_id:
        raise HTTPException(status_code=404, detail=_("business_not_found", locale))
    return current_user.business_id


@legacy_router.get("/me/legacy-visit-currency", response_model=LegacyVisitCurrencyOut,
                   summary="How many old visits have no saved currency")
def preview_legacy_visit_currency(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core import legacy_visit_currency
    return LegacyVisitCurrencyOut(**legacy_visit_currency.preview(db, _owner_business_id(current_user, locale)))


@legacy_router.post("/me/legacy-visit-currency/confirm", response_model=LegacyVisitCurrencyConfirmOut,
                    summary="State the currency of old visits that have none",
                    responses={409: {'description': 'Count changed since the preview, nothing to confirm, or busy.'}})
def confirm_legacy_visit_currency(
    request: Request,
    payload: LegacyVisitCurrencyConfirmIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core import audit_service, legacy_visit_currency as legacy
    business_id = _owner_business_id(current_user, locale)
    try:
        count = legacy.confirm(db, business_id, payload.currency, payload.expected_count, actor=current_user,
                               request_id=audit_service.request_id_for(request))
        db.commit()
    except legacy.LegacyCurrencyCountChanged:
        db.rollback()
        raise HTTPException(409, detail={'code': 'legacy_currency_count_changed',
                                         'message': _('legacy_currency_count_changed', locale)}) from None
    except legacy.LegacyCurrencyNothingToConfirm:
        db.rollback()
        raise HTTPException(409, detail={'code': 'legacy_currency_nothing_to_confirm',
                                         'message': _('legacy_currency_nothing_to_confirm', locale)}) from None
    except legacy.LegacyCurrencyBusy:
        db.rollback()
        raise HTTPException(409, detail={'code': 'visit_price_retry', 'message': _('visit_price_retry', locale)}) from None
    except Exception:
        db.rollback()
        raise
    try:
        from app.api.core.redis_client import invalidate_analytics
        invalidate_analytics()
    except Exception:
        pass
    return LegacyVisitCurrencyConfirmOut(currency=payload.currency, updated_visits=count)


@router.get("/{business_id}", response_model=BusinessOut, summary="Get business by ID")
def get_business(
    business_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business = crud_business.get_business(db=db, business_id=business_id)
    if not business:
        raise HTTPException(
            status_code=404,
            detail=_("business_not_found", locale)
        )
    if current_user.role != "admin" and current_user.business_id != business_id:
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return BusinessOut.model_validate(business)
# what a staff member whose role gives "settings: edit" may change in their salon (W59): the "Booking rules" tab
BOOKING_RULE_FIELDS = frozenset({"timezone", "booking_horizon_days", "booking_lead_time_minutes", "cancel_window_hours",
                                 "late_cancel_window_hours", *NOSHOW_RULE_FIELDS})


def _keeps_booking_rules(db: Session, staff, business_id: int, update: BusinessUpdate) -> bool:
    from app.api.core import roles
    from app.api.core.permissions import staff_business_id
    if not getattr(staff, "role_ref", None) or not update.model_fields_set <= BOOKING_RULE_FIELDS:
        return False
    salon = staff_business_id(db, staff)
    role = roles.resolve(db, staff.role_ref, salon)
    return salon == business_id and role is not None and roles.allows(
        roles.normalize(dict(role.sections or {})), "settings", "edit")


@router.put("/{business_id}", response_model=BusinessOut, summary="Update business")
def update_business(
    business_id: int,
    business_update: BusinessUpdate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business = crud_business.get_business(db=db, business_id=business_id)
    if not business:
        raise HTTPException(
            status_code=404,
            detail=_("business_not_found", locale)
        )
    if current_user.role != "admin":
        from app.api.core.permissions import get_staff_record
        # the owner edits the business, staff of that business don't - except the booking and no-show rules for a
        # role with "settings: edit" (W59)
        staff = get_staff_record(db, current_user)
        is_owner = current_user.business_id == business_id and current_user.role in ("business_owner", "specialist")
        if staff is not None:
            if not _keeps_booking_rules(db, staff, business_id, business_update):
                raise HTTPException(status_code=403, detail=_("not_allowed", locale))
        elif not is_owner:
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    updated_business = crud_business.update_business(
        db=db,
        business=business,
        business_update=business_update
    )
    return updated_business.__dict__ if hasattr(updated_business, '__dict__') else updated_business
@router.delete("/{business_id}", response_model=BusinessOut, summary="Delete business")
def delete_business(
    business_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    business = crud_business.get_business(db=db, business_id=business_id)
    if not business:
        raise HTTPException(
            status_code=404,
            detail=_("business_not_found", locale)
        )
    deleted_business = crud_business.delete_business(db=db, business=business)
    return deleted_business.__dict__ if hasattr(deleted_business, '__dict__') else deleted_business


router.include_router(legacy_router)
