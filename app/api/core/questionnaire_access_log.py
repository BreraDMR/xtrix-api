"""Who opened a guest's questionnaire. Answers may be health data (GDPR art. 9), so every
staff read and download goes to the salon journal - who and when, never the content.
The questionnaire card loads whenever a visit opens, so one person counts once an hour."""
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.api.core import audit_service
from app.api.core.clock import utcnow
from app.db.models.business_audit_event import BusinessAuditEvent
from app.db.models.questionnaire_response import QuestionnaireResponse

REPEAT_WINDOW = timedelta(hours=1)


def _recent(db: Session, action: str, response_id: int, actor_id: Optional[int], changes: dict) -> bool:
    rows = (
        db.query(BusinessAuditEvent.changes)
        .filter(
            BusinessAuditEvent.action == action,
            BusinessAuditEvent.entity_type == "questionnaire",
            BusinessAuditEvent.entity_id == response_id,
            BusinessAuditEvent.actor_user_id == actor_id,
            BusinessAuditEvent.created_at >= utcnow() - REPEAT_WINDOW,
        )
        .limit(20)
        .all()
    )
    return any((row.changes or {}) == changes for row in rows)


def record_access(db: Session, *, action: str, visit, actor, request=None,
                  response: Optional[QuestionnaireResponse] = None, **details: Any) -> None:
    """Log and commit one access; a journal failure never blocks the read itself."""
    if response is None:
        response = (
            db.query(QuestionnaireResponse)
            .filter(QuestionnaireResponse.visit_id == visit.id,
                    QuestionnaireResponse.business_id == visit.business_id)
            .first()
        )
    if response is None:
        # a file uploaded to a form the guest never sent: nothing to hang the entry on
        return
    changes = {"visit_id": visit.id, **details}
    actor_id = getattr(actor, "id", None)
    try:
        if _recent(db, action, response.id, actor_id, changes):
            return
        audit_service.record_event(
            db,
            action=action,
            entity_type="questionnaire",
            entity_id=response.id,
            business_id=visit.business_id,
            changes=changes,
            actor=actor,
            request_id=audit_service.request_id_for(request) if request is not None else None,
        )
        db.commit()
    except Exception:
        db.rollback()
