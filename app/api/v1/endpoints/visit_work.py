"""Formula and before/after photos of a visit (R9), and their history on the client card.

Files go through the api into the files folder (B3): the bytes must be the image type sent, and a file is given
out only after the visit access check. Reading follows the visit access; changing it needs the owner or an admin,
the visit's master, or staff allowed to edit clients.
"""
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import questionnaire_attachments as files
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.section_access import staff_allows
from app.api.core.permissions import can_edit_clients, check_client_access, check_visit_access, require_business_id
from app.db.models.user import User
from app.db.models.visit import Visit
from app.db.models.visit_work import VisitPhoto, VisitWorkRecord
from app.schemas.visit_work import ClientWorkOut, VisitPhotoOut, VisitWorkIn, VisitWorkOut

router = APIRouter()
client_router = APIRouter()

STAFF_ROLES = ("admin", "business_owner", "specialist", "employee")
MAX_PHOTOS_PER_VISIT = 10
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}


def _visit(db: Session, user: User, visit_id: int, locale: str) -> Visit:
    business_id = require_business_id(user, db, locale)
    visit = db.query(Visit).filter(Visit.id == visit_id, Visit.business_id == business_id,
                                   Visit.deleted_at.is_(None)).first()
    if visit is None or not check_visit_access(db, user, visit):
        raise HTTPException(status_code=404, detail=_("visit_not_found", locale))
    return visit


def _require_write(db: Session, user: User, visit: Visit, locale: str) -> None:
    if user.role in ("admin", "business_owner") or can_edit_clients(user, db):
        return
    if visit.specialist_id == user.id and staff_allows(db, user, "visits", "edit"):
        return
    raise HTTPException(status_code=403, detail=_("not_allowed", locale))


def _photo_out(photo: VisitPhoto) -> VisitPhotoOut:
    return VisitPhotoOut(id=photo.id, kind=photo.kind, filename=photo.original_filename,
                         content_type=photo.content_type, size_bytes=photo.size_bytes, uploaded_at=photo.created_at,
                         url=f"/visits/{photo.visit_id}/work/photos/{photo.id}/file")


def _photos(db: Session, visit_ids: list[int]) -> dict[int, list[VisitPhoto]]:
    rows = db.query(VisitPhoto).filter(VisitPhoto.visit_id.in_(visit_ids)).order_by(VisitPhoto.id).all() if visit_ids else []
    grouped: dict[int, list[VisitPhoto]] = {}
    for row in rows:
        grouped.setdefault(row.visit_id, []).append(row)
    return grouped


def _work_out(visit: Visit, record: VisitWorkRecord | None, photos: list[VisitPhoto]) -> dict:
    return {
        "visit_id": visit.id,
        "formula": record.formula if record else None,
        "updated_at": record.updated_at if record else None,
        "updated_by_name": record.updated_by.full_name if record and record.updated_by else None,
        "photos": [_photo_out(photo) for photo in photos],
    }


def _record(db: Session, visit_id: int) -> VisitWorkRecord | None:
    return db.query(VisitWorkRecord).filter(VisitWorkRecord.visit_id == visit_id).first()


@router.get("/{visit_id}/work", response_model=VisitWorkOut, summary="The formula and photos of a visit")
def get_visit_work(
    visit_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    visit = _visit(db, current_user, visit_id, locale)
    return _work_out(visit, _record(db, visit.id), _photos(db, [visit.id]).get(visit.id, []))


@router.put("/{visit_id}/work", response_model=VisitWorkOut, summary="Save the formula of a visit")
def put_visit_work(
    visit_id: int,
    payload: VisitWorkIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    visit = _visit(db, current_user, visit_id, locale)
    _require_write(db, current_user, visit, locale)
    record = _record(db, visit.id)
    formula = (payload.formula or "").strip() or None
    if record is None:
        record = VisitWorkRecord(business_id=visit.business_id, visit_id=visit.id, client_id=visit.client_id)
        db.add(record)
    record.formula = formula
    record.updated_by_id = current_user.id
    record.updated_at = utcnow()
    db.commit()
    db.refresh(record)
    return _work_out(visit, record, _photos(db, [visit.id]).get(visit.id, []))


@router.post("/{visit_id}/work/photos", response_model=VisitPhotoOut, status_code=201,
             summary="Add a before or after photo to a visit")
def add_visit_photo(
    visit_id: int,
    kind: str = Query(..., description="before or after"),
    file: UploadFile = File(...),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    visit = _visit(db, current_user, visit_id, locale)
    _require_write(db, current_user, visit, locale)
    if kind not in ("before", "after"):
        raise HTTPException(status_code=422, detail=_("visit_photo_kind", locale))
    content_type = (file.content_type or "").lower()
    if content_type not in IMAGE_TYPES:
        raise HTTPException(status_code=422, detail=_("visit_photo_type", locale))
    if db.query(VisitPhoto).filter(VisitPhoto.visit_id == visit.id).count() >= MAX_PHOTOS_PER_VISIT:
        raise HTTPException(status_code=409, detail=_("visit_photo_limit", locale))
    key = f"visit-photos/{visit.business_id}/{visit.id}/{uuid4().hex}{files.CONTENT_TYPE_EXTENSIONS[content_type]}"
    try:
        size = files.store(key, content_type, file.file)
    except files.UploadsUnavailable:
        raise HTTPException(status_code=503, detail=_("questionnaire_uploads_unavailable", locale))
    except files.AttachmentTooLarge:
        raise HTTPException(status_code=413, detail=_("visit_photo_too_large", locale))
    except files.AttachmentInvalid:
        raise HTTPException(status_code=422, detail=_("visit_photo_type", locale))
    photo = VisitPhoto(business_id=visit.business_id, visit_id=visit.id, client_id=visit.client_id, kind=kind,
                       storage_key=key, original_filename=files.sanitize_filename(file.filename or "photo"),
                       content_type=content_type, size_bytes=size, uploaded_by_id=current_user.id)
    db.add(photo)
    try:
        db.commit()
    except Exception:
        db.rollback()
        files.remove(key)
        raise
    db.refresh(photo)
    return _photo_out(photo)


def _photo(db: Session, visit: Visit, photo_id: int, locale: str) -> VisitPhoto:
    photo = db.query(VisitPhoto).filter(VisitPhoto.id == photo_id, VisitPhoto.visit_id == visit.id,
                                        VisitPhoto.business_id == visit.business_id).first()
    if photo is None:
        raise HTTPException(status_code=404, detail=_("visit_photo_not_found", locale))
    return photo


@router.get("/{visit_id}/work/photos/{photo_id}/file", summary="Download a visit photo")
def get_visit_photo_file(
    visit_id: int,
    photo_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    photo = _photo(db, _visit(db, current_user, visit_id, locale), photo_id, locale)
    try:
        path = files.stored_path(photo.storage_key)
    except files.UploadsUnavailable:
        raise HTTPException(status_code=503, detail=_("questionnaire_uploads_unavailable", locale))
    if path is None:
        raise HTTPException(status_code=404, detail=_("visit_photo_not_found", locale))
    return FileResponse(path, media_type=photo.content_type, filename=photo.original_filename,
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.delete("/{visit_id}/work/photos/{photo_id}", status_code=204, summary="Delete a visit photo and its file")
def delete_visit_photo(
    visit_id: int,
    photo_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    visit = _visit(db, current_user, visit_id, locale)
    _require_write(db, current_user, visit, locale)
    photo = _photo(db, visit, photo_id, locale)
    key = photo.storage_key
    db.delete(photo)
    db.commit()
    files.remove(key)
    return Response(status_code=204)


@client_router.get("/{client_id}/work", response_model=list[ClientWorkOut],
                   summary="Formulas and photos of the client's visits, newest first")
def get_client_work(
    client_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    if not check_client_access(db, current_user, client_id):
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    with_records = {row[0] for row in db.query(VisitWorkRecord.visit_id).filter(
        VisitWorkRecord.client_id == client_id, VisitWorkRecord.business_id == business_id,
        VisitWorkRecord.formula.isnot(None))}
    with_records |= {row[0] for row in db.query(VisitPhoto.visit_id).filter(
        VisitPhoto.client_id == client_id, VisitPhoto.business_id == business_id)}
    visits = [visit for visit in db.query(Visit).filter(Visit.id.in_(with_records), Visit.deleted_at.is_(None))
              .order_by(Visit.date_start.desc(), Visit.id.desc()).all()
              if check_visit_access(db, current_user, visit)] if with_records else []
    records = {row.visit_id: row for row in db.query(VisitWorkRecord).filter(
        VisitWorkRecord.visit_id.in_([v.id for v in visits]))} if visits else {}
    photos = _photos(db, [visit.id for visit in visits])
    return [ClientWorkOut(**_work_out(visit, records.get(visit.id), photos.get(visit.id, [])),
                          date_start=visit.date_start,
                          service_name=visit.service.name if getattr(visit, "service", None) else None)
            for visit in visits]
