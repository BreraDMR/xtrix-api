"""Owner-facing delivery log for one business.

Only delivery metadata is returned: the outbox payload (which can name a client and visit)
and any management tokens stay out of this view. Recipients are masked.
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import notification_events, notification_preferences, notification_worker
from app.api.core.client_portal_email import KIND as CLIENT_PORTAL_KIND
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.notification_access import section_business_id
from app.api.core.pagination import PaginatedResponse, PaginationParams, MAX_PAGE
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.user import User
from app.db.models.visit import Visit
from app.schemas.notification_delivery import NotificationDeliveryOut

router = APIRouter()

DeliveryStatus = Literal["pending", "processing", "sent", "captured", "skipped", "failed", "cancelled"]
RETRYABLE_STATUSES = ("failed", "skipped")


def _mask(value: str) -> str:
    local, at, domain = value.partition("@")
    if not at:
        return f"{value[:1]}***" if value else "***"
    return f"{local[:1]}***@{domain}"


def _out(row: NotificationOutbox, outdated: bool = False) -> NotificationDeliveryOut:
    return NotificationDeliveryOut(
        id=row.id,
        visit_id=row.visit_id,
        kind=row.kind,
        channel=row.channel,
        recipient=_mask(row.recipient),
        status=row.status,
        attempts=row.attempts or 0,
        provider=row.provider,
        scheduled_at=row.scheduled_at,
        sent_at=row.sent_at,
        last_error=row.last_error,
        retryable=row.status in RETRYABLE_STATUSES and not row.provider_message_id and not outdated,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("", response_model=PaginatedResponse[NotificationDeliveryOut], summary="List notification deliveries")
def list_notification_deliveries(
    status: Optional[DeliveryStatus] = Query(None),
    kind: Optional[str] = Query(None, max_length=50),
    page: int = Query(1, ge=1, le=MAX_PAGE),
    per_page: int = Query(20, ge=1, le=100),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = section_business_id(db, current_user, locale, "campaigns", "view")
    pagination = PaginationParams(page=page, per_page=per_page)
    # phone reminders go through the visitor's own app, not in the salon's name: not the salon's log
    query = db.query(NotificationOutbox).filter(
        NotificationOutbox.business_id == business_id, NotificationOutbox.channel != "push"
    )
    if status:
        query = query.filter(NotificationOutbox.status == status)
    if kind:
        query = query.filter(NotificationOutbox.kind == kind)
    total = query.count()
    rows = (
        query.order_by(desc(NotificationOutbox.created_at), desc(NotificationOutbox.id))
        .offset(pagination.offset)
        .limit(pagination.limit)
        .all()
    )
    # one read for the visits behind the page, so an outdated message is not offered for a retry
    visit_ids = {row.visit_id for row in rows if row.visit_id is not None and row.status in RETRYABLE_STATUSES}
    visits = {visit.id: visit for visit in db.query(Visit).filter(Visit.id.in_(visit_ids)).all()} if visit_ids else {}
    now = utcnow()
    return PaginatedResponse.create(
        items=[_out(row, notification_events.retry_outdated(row, visits.get(row.visit_id), now)) for row in rows],
        total=total,
        page=pagination.page,
        per_page=pagination.per_page,
    )


@router.post("/{message_id}/retry", response_model=NotificationDeliveryOut, summary="Retry a failed delivery")
def retry_notification_delivery(
    message_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = section_business_id(db, current_user, locale, "campaigns", "edit")
    row = (
        db.query(NotificationOutbox)
        .filter(
            NotificationOutbox.id == message_id,
            NotificationOutbox.business_id == business_id,
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail=_("notification_delivery_not_found", locale))
    if row.status not in RETRYABLE_STATUSES or row.provider_message_id:
        raise HTTPException(status_code=409, detail=_("notification_not_retryable", locale))
    visit = db.get(Visit, row.visit_id) if row.visit_id is not None else None
    if notification_events.retry_outdated(row, visit):
        raise HTTPException(status_code=409, detail=_("notification_outdated", locale))
    # a client's sign-in link is transactional: the worker sends it whatever the salon's switch says
    if row.kind != CLIENT_PORTAL_KIND:
        channel = notification_preferences.enabled_channel(db, business_id)
        if channel is None or row.channel != channel:
            raise HTTPException(status_code=409, detail=_("notification_delivery_disabled", locale))
    if not notification_worker.requeue_failed(db, message_id, business_id):
        raise HTTPException(status_code=409, detail=_("notification_not_retryable", locale))
    db.refresh(row)
    return _out(row)
