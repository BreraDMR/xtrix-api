"""The salon's own client fields (D1.1).

The owner describes them (owner-level, like message templates) - or a staff role with "settings: edit" (W65);
everyone in the salon reads the list; staff who may edit clients fill the values in the card of a client they can see.
"""
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import client_fields as fields_core
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.permissions import can_edit_clients, check_client_access, require_business_id
from app.api.core.role_section import role_section_business_id
from app.api.crud import crud_client
from app.db.models.client_field import ClientField, ClientFieldValue
from app.db.models.user import User
from app.schemas.client_field import (
    ClientFieldCreate, ClientFieldOut, ClientFieldUpdate, ClientFieldValueOut, ClientFieldValuesIn,
)

router = APIRouter()
values_router = APIRouter()


def _active(db: Session, business_id: int):
    return db.query(ClientField).filter(ClientField.business_id == business_id, ClientField.archived_at.is_(None))


def _own_field(db: Session, business_id: int, field_id: int, locale: str) -> ClientField:
    field = _active(db, business_id).filter(ClientField.id == field_id).first()
    if field is None:
        raise HTTPException(status_code=404, detail=_("client_field_not_found", locale))
    return field


def _check_shape(kind: str, options, locale: str) -> None:
    if (kind in fields_core.LIST_KINDS) != bool(options):
        raise HTTPException(status_code=422, detail=_("client_field_options_invalid", locale))


def _label_free(db: Session, business_id: int, label: str, locale: str, field_id: int | None = None) -> None:
    query = _active(db, business_id).filter(func.lower(ClientField.label) == label.casefold())
    if field_id is not None:
        query = query.filter(ClientField.id != field_id)
    if query.first() is not None:
        raise HTTPException(status_code=409, detail=_("client_field_label_taken", locale))


@router.get("", response_model=list[ClientFieldOut])
def list_fields(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    return _active(db, business_id).order_by(ClientField.position, ClientField.id).all()


@router.post("", response_model=ClientFieldOut, status_code=201)
def create_field(
    payload: ClientFieldCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = role_section_business_id(db, current_user, locale, "settings")
    _check_shape(payload.kind, payload.options, locale)
    _label_free(db, business_id, payload.label, locale)
    if _active(db, business_id).count() >= fields_core.MAX_FIELDS:
        raise HTTPException(status_code=422, detail=_("client_field_limit", locale))
    last = db.query(func.max(ClientField.position)).filter(ClientField.business_id == business_id).scalar()
    field = ClientField(
        business_id=business_id, label=payload.label, kind=payload.kind,
        options=payload.options if payload.kind in fields_core.LIST_KINDS else None,
        required=payload.required, in_card=payload.in_card, in_visit=payload.in_visit,
        in_booking=payload.in_booking, position=(last + 1) if last is not None else 0,
    )
    db.add(field)
    db.commit()
    db.refresh(field)
    return field


@router.put("/{field_id}", response_model=ClientFieldOut)
def update_field(
    field_id: int,
    payload: ClientFieldUpdate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = role_section_business_id(db, current_user, locale, "settings")
    field = _own_field(db, business_id, field_id, locale)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("label") is not None:
        _label_free(db, business_id, changes["label"], locale, field.id)
    if "options" in changes:
        _check_shape(field.kind, changes["options"], locale)
    for name in ("label", "options", "required", "in_card", "in_visit", "in_booking", "position"):
        if changes.get(name) is not None:
            setattr(field, name, changes[name])
    db.commit()
    db.refresh(field)
    return field


@router.delete("/{field_id}", status_code=204)
def archive_field(
    field_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = role_section_business_id(db, current_user, locale, "settings")
    field = _own_field(db, business_id, field_id, locale)
    # values stay: a field archived by mistake comes back with them
    field.archived_at = utcnow()
    db.commit()
    return Response(status_code=204)


def _client_in_scope(db: Session, user: User, client_id: int, locale: str) -> int:
    if crud_client.get_client(db, client_id) is None:
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    if not check_client_access(db, user, client_id):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return require_business_id(user, db, locale)


def _values(db: Session, business_id: int, client_id: int) -> list[ClientFieldValueOut]:
    rows = (db.query(ClientFieldValue).join(ClientField, ClientField.id == ClientFieldValue.field_id)
            .filter(ClientField.business_id == business_id, ClientField.archived_at.is_(None),
                    ClientFieldValue.client_id == client_id)
            .order_by(ClientField.position, ClientField.id).all())
    return [ClientFieldValueOut(field_id=row.field_id, value=row.value) for row in rows]


@values_router.get("/{client_id}/fields", response_model=list[ClientFieldValueOut])
def get_values(
    client_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = _client_in_scope(db, current_user, client_id, locale)
    return _values(db, business_id, client_id)


@values_router.put("/{client_id}/fields", response_model=list[ClientFieldValueOut])
def save_values(
    client_id: int,
    payload: ClientFieldValuesIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    if not can_edit_clients(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    business_id = _client_in_scope(db, current_user, client_id, locale)
    for key, value in payload.values.items():
        if not key.isdigit():
            raise HTTPException(status_code=404, detail=_("client_field_not_found", locale))
        field = _own_field(db, business_id, int(key), locale)
        row = db.query(ClientFieldValue).filter(ClientFieldValue.field_id == field.id,
                                                ClientFieldValue.client_id == client_id).first()
        if fields_core.is_empty(value):
            if field.required:
                db.rollback()
                raise HTTPException(status_code=422, detail=_("client_field_required", locale))
            if row is not None:
                db.delete(row)
            continue
        try:
            cleaned = fields_core.clean_value(field, value)
        except fields_core.FieldValueError as exc:
            db.rollback()
            raise HTTPException(status_code=422, detail=_(exc.code, locale)) from exc
        if row is None:
            db.add(ClientFieldValue(field_id=field.id, client_id=client_id, value=cleaned))
        else:
            row.value = cleaned
    db.commit()
    return _values(db, business_id, client_id)
