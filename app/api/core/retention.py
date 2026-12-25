"""LEGAL-06 (XT-648): erase records after their retention period.

Erasing cannot be undone, so each period is a setting and 0 keeps everything (the default until the periods are
agreed; questions to the lawyer in pravo/README.md). The daily worker job erases at most BATCH rows of each kind a
run, oldest first; a row exactly at the boundary stays. Unsent outbox rows are never erased: they are still work.
Questionnaire files leave the disk only after the rows are gone, so a failed commit keeps both.
"""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.logger import logger
from app.db.models.assistant_conversation import AssistantConversation
from app.db.models.audit_log import AuditLog
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.questionnaire_attachment import QuestionnaireAttachment
from app.db.models.questionnaire_response import QuestionnaireResponse
from app.db.session import SessionLocal

BATCH = 5000
FINISHED = ("sent", "captured", "failed", "cancelled", "skipped")


def _erase(db: Session, model, stamp, cutoff: datetime, *extra) -> int:
    ids = select(model.id).where(stamp < cutoff, *extra).order_by(stamp).limit(BATCH)
    return db.execute(delete(model).where(model.id.in_(ids)).execution_options(synchronize_session=False)).rowcount


def run(db: Session, now: Optional[datetime] = None) -> dict[str, int]:
    """Erase what is past its period; returns {kind: rows erased} for the periods that are on."""
    from app.api.core.client_privacy import remove_files
    now = now or utcnow()
    done: dict[str, int] = {}
    keys: list[str] = []
    if settings.retention_outbox_days:
        done["outbox"] = _erase(db, NotificationOutbox, NotificationOutbox.created_at,
                                now - timedelta(days=settings.retention_outbox_days),
                                NotificationOutbox.status.in_(FINISHED))
    if settings.retention_audit_days:
        done["audit"] = _erase(db, AuditLog, AuditLog.created_at, now - timedelta(days=settings.retention_audit_days))
    if settings.retention_assistant_days:
        # the messages go with their chat (ON DELETE CASCADE)
        done["assistant"] = _erase(db, AssistantConversation, AssistantConversation.updated_at,
                                   now - timedelta(days=settings.retention_assistant_days))
    if settings.retention_questionnaire_days:
        cutoff = now - timedelta(days=settings.retention_questionnaire_days)
        done["questionnaire_answers"] = _erase(db, QuestionnaireResponse, QuestionnaireResponse.created_at, cutoff)
        old = select(QuestionnaireAttachment.id, QuestionnaireAttachment.storage_key).where(
            QuestionnaireAttachment.created_at < cutoff).order_by(QuestionnaireAttachment.created_at).limit(BATCH)
        rows = db.execute(old).all()
        keys = [key for _id, key in rows if key]
        if rows:
            db.execute(delete(QuestionnaireAttachment).where(QuestionnaireAttachment.id.in_([i for i, _k in rows])))
        done["questionnaire_files"] = len(rows)
    db.commit()
    if keys:
        remove_files(keys)
    return done


def run_scheduled() -> dict[str, int]:
    with SessionLocal() as db:
        done = run(db)
    if any(done.values()):
        logger.info(f"retention erased {done}")
    return done
