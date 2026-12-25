"""Questionnaire file uploads and permission-checked downloads, both through the API.

The guest reserves an attachment, then posts the file to it with the questionnaire token;
staff download it after the visit access check. A client-supplied storage key is never accepted.
"""
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import questionnaire_access, questionnaire_access_log, questionnaire_attachments as attachments
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.permissions import check_visit_access
from app.api.middleware.rate_limit import PUBLIC_QUESTIONNAIRE_SUBMIT_LIMIT, limiter
from app.db.models.questionnaire_attachment import QuestionnaireAttachment
from app.db.models.questionnaire_response import QuestionnaireResponse
from app.db.models.user import User
from app.db.models.visit import Visit
from app.schemas.questionnaire import (
    QuestionnaireAttachmentCreate,
    QuestionnaireAttachmentOut,
    QuestionnaireAttachmentUploadOut,
)

router = APIRouter()
staff_router = APIRouter()


def _resolve(raw_token: Optional[str], db: Session, locale: str):
    try:
        return questionnaire_access.resolve_token(db, raw_token)
    except questionnaire_access.QuestionnaireTokenInvalid:
        raise HTTPException(
            status_code=404, detail=_("questionnaire_link_unavailable", locale)
        )


def _ensure_open(db: Session, visit_id: int, locale: str) -> None:
    # XT-1167: the files belong to the answers; once those are sent the link takes no more files
    sent = db.query(QuestionnaireResponse.id).filter(QuestionnaireResponse.visit_id == visit_id).first()
    if sent:
        raise HTTPException(status_code=409, detail=_("questionnaire_attachment_closed", locale))


def _attachment_out(attachment: QuestionnaireAttachment, url: Optional[str] = None):
    return QuestionnaireAttachmentOut(
        id=attachment.id,
        filename=attachment.original_filename,
        content_type=attachment.content_type,
        size_bytes=attachment.size_bytes,
        uploaded_at=attachment.uploaded_at,
        url=url,
    )


@router.post(
    "/attachments",
    response_model=QuestionnaireAttachmentUploadOut,
    summary="Reserve a private upload for a questionnaire",
)
@limiter.limit(PUBLIC_QUESTIONNAIRE_SUBMIT_LIMIT)
def create_attachment(
    request: Request,
    payload: QuestionnaireAttachmentCreate,
    x_questionnaire_token: Optional[str] = Header(None, alias="X-Questionnaire-Token"),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    token, version, visit = _resolve(x_questionnaire_token, db, locale)
    if payload.content_type not in attachments.ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=422, detail=_("questionnaire_attachment_type", locale)
        )
    # one reservation at a time per visit, otherwise two tabs both see 4 and both insert
    db.query(Visit.id).filter(Visit.id == visit.id).with_for_update().first()
    _ensure_open(db, visit.id, locale)
    # a reservation nobody uploaded into is dead weight;
    # drop it so a guest who closed the tab can still upload
    abandoned_before = utcnow() - timedelta(seconds=attachments.UPLOAD_URL_TTL + 60)
    db.query(QuestionnaireAttachment).filter(
        QuestionnaireAttachment.visit_id == visit.id,
        QuestionnaireAttachment.uploaded_at.is_(None),
        QuestionnaireAttachment.created_at < abandoned_before,
    ).delete(synchronize_session=False)
    used = (
        db.query(QuestionnaireAttachment.id)
        .filter(QuestionnaireAttachment.visit_id == visit.id)
        .count()
    )
    if used >= attachments.MAX_ATTACHMENTS_PER_VISIT:
        raise HTTPException(
            status_code=409, detail=_("questionnaire_attachment_limit", locale)
        )

    key = attachments.build_storage_key(token.business_id, visit.id, payload.content_type)
    try:
        attachments.ensure_storage()
    except attachments.UploadsUnavailable:
        raise HTTPException(
            status_code=503, detail=_("questionnaire_uploads_unavailable", locale)
        )

    attachment = QuestionnaireAttachment(
        business_id=token.business_id,
        visit_id=visit.id,
        version_id=version.id,
        token_id=token.id,
        storage_key=key,
        original_filename=attachments.sanitize_filename(payload.filename),
        content_type=payload.content_type,
        size_bytes=payload.size_bytes,
    )
    db.add(attachment)
    db.commit()
    db.refresh(attachment)
    return QuestionnaireAttachmentUploadOut(
        attachment_id=attachment.id,
        upload_url=f"/public/questionnaires/attachments/{attachment.id}/file",
    )


def _guest_attachment(db: Session, attachment_id: int, raw_token: Optional[str], locale: str):
    token, _version, visit = _resolve(raw_token, db, locale)
    attachment = (
        db.query(QuestionnaireAttachment)
        .filter(
            QuestionnaireAttachment.id == attachment_id,
            QuestionnaireAttachment.visit_id == visit.id,
            QuestionnaireAttachment.business_id == token.business_id,
        )
        .first()
    )
    if not attachment:
        raise HTTPException(
            status_code=404, detail=_("questionnaire_attachment_not_found", locale)
        )
    return attachment


@router.post(
    "/attachments/{attachment_id}/file",
    response_model=QuestionnaireAttachmentOut,
    summary="Upload the file of a reserved questionnaire attachment",
)
@limiter.limit(PUBLIC_QUESTIONNAIRE_SUBMIT_LIMIT)
def upload_attachment(
    request: Request,
    attachment_id: int,
    file: UploadFile = File(...),
    x_questionnaire_token: Optional[str] = Header(None, alias="X-Questionnaire-Token"),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    attachment = _guest_attachment(db, attachment_id, x_questionnaire_token, locale)
    # one upload per reservation; the row lock keeps two parallel posts from both writing
    db.query(QuestionnaireAttachment.id).filter(QuestionnaireAttachment.id == attachment.id).with_for_update().first()
    db.refresh(attachment)
    if attachment.uploaded_at:
        raise HTTPException(
            status_code=409, detail=_("questionnaire_attachment_uploaded", locale)
        )
    _ensure_open(db, attachment.visit_id, locale)
    try:
        size = attachments.store(attachment.storage_key, attachment.content_type, file.file)
    except attachments.AttachmentTooLarge:
        raise HTTPException(
            status_code=413, detail=_("questionnaire_attachment_invalid", locale)
        )
    except attachments.AttachmentInvalid:
        raise HTTPException(
            status_code=422, detail=_("questionnaire_attachment_invalid", locale)
        )
    except attachments.UploadsUnavailable:
        raise HTTPException(
            status_code=503, detail=_("questionnaire_uploads_unavailable", locale)
        )
    attachment.size_bytes = size
    attachment.uploaded_at = utcnow()
    db.commit()
    db.refresh(attachment)
    return _attachment_out(attachment)


@router.post(
    "/attachments/{attachment_id}/complete",
    response_model=QuestionnaireAttachmentOut,
    summary="Confirm that a reserved attachment has its file",
)
@limiter.limit(PUBLIC_QUESTIONNAIRE_SUBMIT_LIMIT)
def complete_attachment(
    request: Request,
    attachment_id: int,
    x_questionnaire_token: Optional[str] = Header(None, alias="X-Questionnaire-Token"),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
):
    # the upload itself completes the attachment; this stays for clients of the two-step flow
    attachment = _guest_attachment(db, attachment_id, x_questionnaire_token, locale)
    if not attachment.uploaded_at:
        raise HTTPException(
            status_code=409, detail=_("questionnaire_attachment_missing", locale)
        )
    return _attachment_out(attachment)


@staff_router.get(
    "/{visit_id}/questionnaire/attachments",
    response_model=list[QuestionnaireAttachmentOut],
    summary="List a visit's questionnaire files with permission-checked links",
)
def list_visit_attachments(
    visit_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(
        deps.role_required("admin", "business_owner", "specialist", "employee")
    ),
    locale: str = Depends(deps.get_locale),
):
    visit = _staff_visit(db, visit_id, current_user, locale)
    uploaded = (
        db.query(QuestionnaireAttachment)
        .filter(
            QuestionnaireAttachment.visit_id == visit.id,
            QuestionnaireAttachment.business_id == visit.business_id,
            QuestionnaireAttachment.uploaded_at.isnot(None),
        )
        .order_by(QuestionnaireAttachment.created_at, QuestionnaireAttachment.id)
        .all()
    )
    return [
        _attachment_out(attachment, f"/visits/{visit.id}/questionnaire/attachments/{attachment.id}/file")
        for attachment in uploaded
    ]


def _staff_visit(db: Session, visit_id: int, current_user: User, locale: str) -> Visit:
    visit = (
        db.query(Visit)
        .filter(Visit.id == visit_id, Visit.deleted_at.is_(None))
        .first()
    )
    if not visit:
        raise HTTPException(status_code=404, detail=_("visit_not_found", locale))
    if not check_visit_access(db, current_user, visit):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return visit


@staff_router.get(
    "/{visit_id}/questionnaire/attachments/{attachment_id}/file",
    response_class=FileResponse,
    summary="Download one questionnaire file of a visit",
)
def download_visit_attachment(
    request: Request,
    visit_id: int,
    attachment_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(
        deps.role_required("admin", "business_owner", "specialist", "employee")
    ),
    locale: str = Depends(deps.get_locale),
):
    visit = _staff_visit(db, visit_id, current_user, locale)
    attachment = (
        db.query(QuestionnaireAttachment)
        .filter(
            QuestionnaireAttachment.id == attachment_id,
            QuestionnaireAttachment.visit_id == visit.id,
            QuestionnaireAttachment.business_id == visit.business_id,
            QuestionnaireAttachment.uploaded_at.isnot(None),
        )
        .first()
    )
    not_found = HTTPException(status_code=404, detail=_("questionnaire_attachment_not_found", locale))
    if not attachment:
        raise not_found
    try:
        path = attachments.stored_path(attachment.storage_key)
    except attachments.UploadsUnavailable:
        raise HTTPException(status_code=503, detail=_("questionnaire_uploads_unavailable", locale))
    if path is None:
        raise not_found
    questionnaire_access_log.record_access(
        db, action="questionnaire.downloaded", visit=visit, actor=current_user, request=request,
        file="attachment", attachment_id=attachment.id,
    )
    # always a download, never rendered on the API origin; the browser must not guess the type
    return FileResponse(
        path,
        media_type=attachment.content_type,
        filename=attachment.original_filename,
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )
