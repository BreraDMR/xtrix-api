"""Roles of the salon (I1): the ready ones and the salon's own; what the current user may do."""
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import roles
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.permissions import get_staff_record, staff_business_id
from app.db.models.employee import Employee
from app.db.models.salon_role import SalonRole
from app.db.models.user import User
from app.schemas.business import MyPermissionsOut, SalonRoleCreate, SalonRoleOut, SalonRolesOut, SalonRoleUpdate

router = APIRouter()

READY_NAMES = {"admin": "Administrator", "master": "Master", "accountant": "Accountant", "readonly": "Read only"}


def _salon_id(current_user: User, locale: str) -> int:
    # roles are set up by the salon's owners, like client fields and resources
    if current_user.role != "business_owner" or not current_user.business_id:
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return current_user.business_id


def _out(role: SalonRole) -> SalonRoleOut:
    return SalonRoleOut(ref=f"custom:{role.id}", id=role.id, name=role.name, builtin=False,
                        sections=roles.normalize(dict(role.sections or {})), hide_contacts=role.hide_contacts,
                        hide_amounts=role.hide_amounts)


def _sections(raw: dict, locale: str) -> dict:
    try:
        return roles.normalize(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail=_("role_sections_invalid", locale))


def _own(db: Session, business_id: int, role_id: int, locale: str) -> SalonRole:
    role = db.query(SalonRole).filter(SalonRole.id == role_id, SalonRole.business_id == business_id,
                                      SalonRole.archived_at.is_(None)).with_for_update().first()
    if role is None:
        raise HTTPException(status_code=404, detail=_("role_not_found", locale))
    return role


def _name_free(db: Session, business_id: int, name: str, locale: str, except_id: int | None = None) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail=_("role_sections_invalid", locale))
    query = db.query(SalonRole.id).filter(SalonRole.business_id == business_id, SalonRole.archived_at.is_(None),
                                          func.lower(SalonRole.name) == name.lower())
    if except_id is not None:
        query = query.filter(SalonRole.id != except_id)
    if query.first():
        raise HTTPException(status_code=409, detail=_("role_name_taken", locale))
    return name


@router.get("", response_model=SalonRolesOut, summary="Roles of the salon")
def list_roles(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
               locale: str = Depends(deps.get_locale)):
    business_id = _salon_id(current_user, locale)
    ready = [SalonRoleOut(ref=ref, name=READY_NAMES[ref], builtin=True, sections=dict(role.sections),
                          hide_contacts=role.hide_contacts, hide_amounts=role.hide_amounts)
             for ref, role in roles.READY.items()]
    own = (db.query(SalonRole).filter(SalonRole.business_id == business_id, SalonRole.archived_at.is_(None))
           .order_by(SalonRole.name, SalonRole.id).all())
    return SalonRolesOut(sections=list(roles.SECTIONS), roles=ready + [_out(role) for role in own])


@router.get("/mine", response_model=MyPermissionsOut, summary="What I may do, by section")
def my_permissions(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                   locale: str = Depends(deps.get_locale)):
    staff = get_staff_record(db, current_user)
    if staff:
        effective = roles.staff_effective(db, staff, staff_business_id(db, staff))
        return MyPermissionsOut(role=effective.role, sections=effective.sections,
                                hide_contacts=effective.hide_contacts, hide_amounts=effective.hide_amounts)
    if current_user.role in ("business_owner", "admin") or (
            current_user.role == "specialist" and current_user.employer_id is None):
        return MyPermissionsOut(role="owner", sections={section: "edit" for section in roles.SECTIONS})
    raise HTTPException(status_code=403, detail=_("not_allowed", locale))


@router.post("", response_model=SalonRoleOut, status_code=201, summary="Make a salon role")
def create_role(body: SalonRoleCreate, db: Session = Depends(deps.get_db),
                current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = _salon_id(current_user, locale)
    sections = _sections(body.sections, locale)
    name = _name_free(db, business_id, body.name, locale)
    role = SalonRole(business_id=business_id, name=name, sections=sections, hide_contacts=body.hide_contacts,
                     hide_amounts=body.hide_amounts)
    db.add(role)
    db.commit()
    db.refresh(role)
    return _out(role)


@router.put("/{role_id}", response_model=SalonRoleOut, summary="Change a salon role")
def update_role(role_id: int, body: SalonRoleUpdate, db: Session = Depends(deps.get_db),
                current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = _salon_id(current_user, locale)
    role = _own(db, business_id, role_id, locale)
    if body.name is not None:
        role.name = _name_free(db, business_id, body.name, locale, except_id=role.id)
    if body.sections is not None:
        role.sections = _sections(body.sections, locale)
    if body.hide_contacts is not None:
        role.hide_contacts = body.hide_contacts
    if body.hide_amounts is not None:
        role.hide_amounts = body.hide_amounts
    db.commit()
    db.refresh(role)
    return _out(role)


@router.delete("/{role_id}", status_code=204, summary="Remove a salon role")
def delete_role(role_id: int, db: Session = Depends(deps.get_db),
                current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = _salon_id(current_user, locale)
    role = _own(db, business_id, role_id, locale)
    in_use = db.query(Employee.id).filter(Employee.role_ref == f"custom:{role.id}", Employee.is_active.is_(True)).first()
    if in_use:
        # nobody silently loses or gains rights: give them another role first
        raise HTTPException(status_code=409, detail=_("role_in_use", locale))
    role.archived_at = utcnow()
    db.commit()
    return Response(status_code=204)
