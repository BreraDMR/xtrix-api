"""The salon's own client fields (D1.1).

The owner describes them (owner-level, like message templates) - or a staff role with "settings: edit" (W65);
everyone in the salon reads the list; staff who may edit clients fill the values in the card of a client they can see.

A `file` field (W94) takes its value through an upload into the files folder (B3, like questionnaire
attachments): JPEG, PNG, WebP or PDF up to 10 MB, the bytes must be the type sent. Reading and downloading
follow the values; uploading and removing need the right to edit clients. The online booking never asks it.
"""
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import client_fields as fields_core
from app.api.core import questionnaire_attachments as files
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


def _check_booking(kind: str, in_booking, locale: str) -> None:
    if kind == fields_core.FILE_KIND and in_booking:
        raise HTTPException(status_code=422, detail=_("client_field_file_not_in_booking", locale))


def _roles(db: Session, business_id: int, refs: list[str], locale: str) -> list[str]:
    cleaned = fields_core.clean_roles(db, business_id, refs)
    if cleaned is None:
        raise HTTPException(status_code=422, detail=_("client_field_roles_invalid", locale))
    return cleaned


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
    hidden = fields_core.hidden_field_ids(db, current_user, business_id)
    return [field for field in _active(db, business_id).order_by(ClientField.position, ClientField.id)
            if field.id not in hidden]


@router.post("", response_model=ClientFieldOut, status_code=201)
def create_field(
    payload: ClientFieldCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = role_section_business_id(db, current_user, locale, "settings")
    _check_shape(payload.kind, payload.options, locale)
    _check_booking(payload.kind, payload.in_booking, locale)
    _label_free(db, business_id, payload.label, locale)
    if _active(db, business_id).count() >= fields_core.MAX_FIELDS:
        raise HTTPException(status_code=422, detail=_("client_field_limit", locale))
    last = db.query(func.max(ClientField.position)).filter(ClientField.business_id == business_id).scalar()
    field = ClientField(
        business_id=business_id, label=payload.label, kind=payload.kind,
        options=payload.options if payload.kind in fields_core.LIST_KINDS else None,
        required=payload.required, in_card=payload.in_card, in_visit=payload.in_visit,
        in_booking=payload.in_booking, position=(last + 1) if last is not None else 0,
        visible_roles=_roles(db, business_id, payload.visible_roles, locale) or None,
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
    _check_booking(field.kind, changes.get("in_booking"), locale)
    for name in ("label", "options", "required", "in_card", "in_visit", "in_booking", "position"):
        if changes.get(name) is not None:
            setattr(field, name, changes[name])
    if changes.get("visible_roles") is not None:
        field.visible_roles = _roles(db, business_id, changes["visible_roles"], locale) or None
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


def _values(db: Session, business_id: int, client_id: int, hidden: set[int]) -> list[ClientFieldValueOut]:
    rows = (db.query(ClientFieldValue, ClientField).join(ClientField, ClientField.id == ClientFieldValue.field_id)
            .filter(ClientField.business_id == business_id, ClientField.archived_at.is_(None),
                    ClientFieldValue.client_id == client_id)
            .order_by(ClientField.position, ClientField.id).all())
    return [ClientFieldValueOut(field_id=row.field_id, value=fields_core.public_value(field, row.value, client_id))
            for row, field in rows if field.id not in hidden]


@values_router.get("/{client_id}/fields", response_model=list[ClientFieldValueOut])
def get_values(
    client_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = _client_in_scope(db, current_user, client_id, locale)
    return _values(db, business_id, client_id, fields_core.hidden_field_ids(db, current_user, business_id))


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
    hidden = fields_core.hidden_field_ids(db, current_user, business_id)
    removed: list[str] = []
    for key, value in payload.values.items():
        if not key.isdigit() or int(key) in hidden:
            raise HTTPException(status_code=404, detail=_("client_field_not_found", locale))
        field = _own_field(db, business_id, int(key), locale)
        row = db.query(ClientFieldValue).filter(ClientFieldValue.field_id == field.id,
                                                ClientFieldValue.client_id == client_id).first()
        if fields_core.is_empty(value):
            if field.required:
                db.rollback()
                raise HTTPException(status_code=422, detail=_("client_field_required", locale))
            if row is not None:
                if key_ := fields_core.file_key(row.value):
                    removed.append(key_)
                db.delete(row)
            continue
        if field.kind == fields_core.FILE_KIND:
            # the card sends back what it got (maybe from before a new upload): the stored file stays;
            # anything else is not a file upload
            if row is None or not isinstance(value, dict) \
                    or value.get("url") != fields_core.public_value(field, row.value, client_id)["url"]:
                db.rollback()
                raise HTTPException(status_code=422, detail=_("client_field_value_invalid", locale))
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
    for key_ in removed:
        files.remove(key_)
    return _values(db, business_id, client_id, hidden)


def _file_field(db: Session, user: User, client_id: int, field_id: int, locale: str):
    business_id = _client_in_scope(db, user, client_id, locale)
    field = _own_field(db, business_id, field_id, locale)
    if field.id in fields_core.hidden_field_ids(db, user, business_id):
        raise HTTPException(status_code=404, detail=_("client_field_not_found", locale))
    if field.kind != fields_core.FILE_KIND:
        raise HTTPException(status_code=422, detail=_("client_field_value_invalid", locale))
    row = db.query(ClientFieldValue).filter(ClientFieldValue.field_id == field.id,
                                            ClientFieldValue.client_id == client_id).first()
    return business_id, field, row


@values_router.post("/{client_id}/fields/{field_id}/file", response_model=ClientFieldValueOut, status_code=201,
                    summary="Upload the file of a client field; replaces the one there")
def upload_field_file(
    client_id: int,
    field_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    if not can_edit_clients(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    business_id, field, row = _file_field(db, current_user, client_id, field_id, locale)
    content_type = (file.content_type or "").lower()
    if content_type not in files.ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=422, detail=_("client_field_file_type", locale))
    key = f"client-fields/{business_id}/{client_id}/{uuid4().hex}{files.CONTENT_TYPE_EXTENSIONS[content_type]}"
    try:
        size = files.store(key, content_type, file.file)
    except files.UploadsUnavailable:
        raise HTTPException(status_code=503, detail=_("questionnaire_uploads_unavailable", locale))
    except files.AttachmentTooLarge:
        raise HTTPException(status_code=413, detail=_("client_field_file_too_large", locale))
    except files.AttachmentInvalid:
        raise HTTPException(status_code=422, detail=_("client_field_file_type", locale))
    value = {"key": key, "filename": files.sanitize_filename(file.filename or "file"),
             "content_type": content_type, "size_bytes": size, "uploaded_at": utcnow().isoformat()}
    old = fields_core.file_key(row.value) if row is not None else None
    if row is None:
        row = ClientFieldValue(field_id=field.id, client_id=client_id, value=value)
        db.add(row)
    else:
        row.value = value
    try:
        db.commit()
    except Exception:
        db.rollback()
        files.remove(key)
        raise
    if old and old != key:
        files.remove(old)
    return ClientFieldValueOut(field_id=field.id, value=fields_core.public_value(field, value, client_id))


@values_router.get("/{client_id}/fields/{field_id}/file", summary="Download the file of a client field")
def download_field_file(
    client_id: int,
    field_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    _business_id, _field, row = _file_field(db, current_user, client_id, field_id, locale)
    key = fields_core.file_key(row.value) if row is not None else None
    if key is None:
        raise HTTPException(status_code=404, detail=_("client_field_not_found", locale))
    try:
        path = files.stored_path(key)
    except files.UploadsUnavailable:
        raise HTTPException(status_code=503, detail=_("questionnaire_uploads_unavailable", locale))
    if path is None:
        raise HTTPException(status_code=404, detail=_("client_field_not_found", locale))
    return FileResponse(path, media_type=row.value.get("content_type") or "application/octet-stream",
                        filename=row.value.get("filename") or "file",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@values_router.delete("/{client_id}/fields/{field_id}/file", status_code=204,
                      summary="Remove the file of a client field, from the disk too")
def delete_field_file(
    client_id: int,
    field_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    if not can_edit_clients(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    _business_id, field, row = _file_field(db, current_user, client_id, field_id, locale)
    if row is None:
        raise HTTPException(status_code=404, detail=_("client_field_not_found", locale))
    if field.required:
        raise HTTPException(status_code=422, detail=_("client_field_required", locale))
    key = fields_core.file_key(row.value)
    db.delete(row)
    db.commit()
    if key:
        files.remove(key)
    return Response(status_code=204)
