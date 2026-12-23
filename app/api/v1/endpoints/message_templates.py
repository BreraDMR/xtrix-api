"""The salon's own texts for visit messages (C3): owner-level, like the notification settings."""
from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import notification_templates as templates
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.notification_access import section_business_id
from app.db.models.business import Business
from app.db.models.message_template import MessageTemplate
from app.db.models.user import User
from app.schemas.message_template import (
    MessageTemplateOut, MessageTemplatePreviewIn, MessageTemplateSaveIn, MessageTemplatePreviewOut,
    MessageTemplatesOut, TemplateKind, TemplateLanguage,
)

router = APIRouter()

# what a preview shows for the client and the service
_SAMPLE = {
    "en": ("Anna Smith", "Manicure"),
    "ru": ("Анна Иванова", "Маникюр"),
    "cs": ("Jana Nováková", "Manikúra"),
    "pl": ("Anna Kowalska", "Manicure"),
    "de": ("Anna Müller", "Maniküre"),
}


def _row(db: Session, business_id: int, kind: str, language: str) -> MessageTemplate | None:
    return db.query(MessageTemplate).filter(MessageTemplate.business_id == business_id, MessageTemplate.kind == kind,
                                            MessageTemplate.language == language).first()


@router.get("", response_model=MessageTemplatesOut)
def list_templates(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = section_business_id(db, current_user, locale, "campaigns", "view")
    own = {(row.kind, row.language): row for row in
           db.query(MessageTemplate).filter(MessageTemplate.business_id == business_id)}
    items = []
    for kind in templates.TEMPLATE_KINDS:
        for language in templates.TEMPLATE_LANGUAGES:
            default_subject, default_body = templates.default_template(kind, language)
            row = own.get((kind, language))
            items.append(MessageTemplateOut(
                kind=kind, language=language, subject=row.subject if row else default_subject,
                body=row.body if row else default_body, customized=row is not None,
                default_subject=default_subject, default_body=default_body))
    return MessageTemplatesOut(variables=list(templates.TEMPLATE_VARIABLES), footer=templates.FOOTER, templates=items)


@router.put("", response_model=MessageTemplateOut)
def save_template(
    payload: MessageTemplateSaveIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = section_business_id(db, current_user, locale, "campaigns", "edit")
    kind, language = payload.kind, payload.language
    row = _row(db, business_id, kind, language)
    if row is None:
        row = MessageTemplate(business_id=business_id, kind=kind, language=language)
        db.add(row)
    row.subject, row.body = payload.subject, payload.body
    db.commit()
    default_subject, default_body = templates.default_template(kind, language)
    return MessageTemplateOut(kind=kind, language=language, subject=row.subject, body=row.body, customized=True,
                              default_subject=default_subject, default_body=default_body)


@router.delete("", status_code=204)
def reset_template(
    kind: TemplateKind = Query(...),
    language: TemplateLanguage = Query(...),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Back to the built-in text; nothing to reset is fine too."""
    business_id = section_business_id(db, current_user, locale, "campaigns", "edit")
    row = _row(db, business_id, kind, language)
    if row is not None:
        db.delete(row)
        db.commit()
    return Response(status_code=204)


@router.post("/preview", response_model=MessageTemplatePreviewOut)
def preview_template(
    payload: MessageTemplatePreviewIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """The text as a client would get it, with sample values; nothing is saved or sent."""
    business_id = section_business_id(db, current_user, locale, "campaigns", "view")
    business = db.get(Business, business_id)
    team = business.name if business else "Xtrix"
    name, service = _SAMPLE[payload.language]
    when = templates.format_when((utcnow() + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
                                 .isoformat(), business.timezone if business else None)
    values = {"name": name, "when": when, "service": service, "team": team,
              "link": f"{settings.frontend_url.rstrip('/')}/manage#token=…",
              "sign": templates.sign(payload.language, team)}
    return MessageTemplatePreviewOut(
        subject=templates.fill(payload.subject, values),
        text=templates.with_footer(templates.fill(payload.body, values), payload.language))
