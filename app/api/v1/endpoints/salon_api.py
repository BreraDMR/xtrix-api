"""R22: the owner's API keys and webhooks, and the read-only API a key opens.

Keys and hooks: the owner (or a solo specialist) of the current salon, like the salon's other settings.
`/integrations/v1/*`: only the X-Api-Key header counts - a CRM login token is not a key - and every
query is scoped to the key's salon.
"""
from datetime import date, datetime, time, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import salon_api_keys, salon_webhooks
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.notification_access import notification_business_id
from app.api.middleware.rate_limit import limiter
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.salon_api import SalonApiKey, SalonWebhook
from app.db.models.service import Service
from app.db.models.user import User
from app.db.models.visit import Visit
from app.schemas.salon_api import (
    ApiKeyCreate, ApiKeyIssuedOut, ApiKeyOut, IntegrationClient, IntegrationClientsOut, IntegrationService,
    IntegrationServicesOut, IntegrationVisit, IntegrationVisitsOut, WebhookCreate, WebhookCreatedOut, WebhookOut,
)

router = APIRouter()
integrations = APIRouter()
INTEGRATION_LIMIT = "120/minute"


# --- the owner's keys ----------------------------------------------------------------------------------

@router.get("/api-keys", response_model=list[ApiKeyOut], summary="The salon's read-only API keys (R22)")
def list_keys(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
              locale: str = Depends(deps.get_locale)):
    business_id = notification_business_id(db, current_user, locale)
    return salon_api_keys.active(db, business_id).order_by(SalonApiKey.id).all()


@router.post("/api-keys", response_model=ApiKeyIssuedOut, status_code=201, summary="Issue a read-only API key (R22)")
def issue_key(payload: ApiKeyCreate, db: Session = Depends(deps.get_db),
              current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = notification_business_id(db, current_user, locale)
    if salon_api_keys.active(db, business_id).count() >= salon_api_keys.MAX_KEYS:
        raise HTTPException(status_code=409, detail=_("api_key_limit", locale))
    row, raw = salon_api_keys.issue(db, business_id, payload.name.strip(), current_user.id)
    db.commit()
    return ApiKeyIssuedOut(id=row.id, name=row.name, prefix=row.prefix, created_at=row.created_at,
                           last_used_at=None, key=raw)


@router.delete("/api-keys/{key_id}", status_code=204, response_class=Response, summary="Revoke an API key (R22)")
def revoke_key(key_id: int, db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
               locale: str = Depends(deps.get_locale)):
    business_id = notification_business_id(db, current_user, locale)
    row = salon_api_keys.active(db, business_id).filter(SalonApiKey.id == key_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail=_("api_key_not_found", locale))
    row.revoked_at = utcnow()
    db.commit()
    return Response(status_code=204)


# --- the owner's webhooks ------------------------------------------------------------------------------

def _own_hooks(db: Session, business_id: int):
    return db.query(SalonWebhook).filter(SalonWebhook.business_id == business_id)


@router.get("/webhooks", response_model=list[WebhookOut], summary="The salon's visit webhooks (R22)")
def list_hooks(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
               locale: str = Depends(deps.get_locale)):
    business_id = notification_business_id(db, current_user, locale)
    return _own_hooks(db, business_id).order_by(SalonWebhook.id).all()


@router.post("/webhooks", response_model=WebhookCreatedOut, status_code=201, summary="Add a visit webhook (R22)")
def add_hook(payload: WebhookCreate, db: Session = Depends(deps.get_db),
             current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = notification_business_id(db, current_user, locale)
    if _own_hooks(db, business_id).count() >= salon_webhooks.MAX_HOOKS:
        raise HTTPException(status_code=409, detail=_("webhook_limit", locale))
    row = SalonWebhook(business_id=business_id, url=payload.url, secret=salon_webhooks.new_secret(),
                       events=list(payload.events), is_active=True)
    db.add(row)
    db.commit()
    db.refresh(row)
    return WebhookCreatedOut.model_validate({**WebhookOut.model_validate(row).model_dump(), "secret": row.secret})


@router.delete("/webhooks/{webhook_id}", status_code=204, response_class=Response, summary="Remove a webhook (R22)")
def remove_hook(webhook_id: int, db: Session = Depends(deps.get_db),
                current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = notification_business_id(db, current_user, locale)
    row = _own_hooks(db, business_id).filter(SalonWebhook.id == webhook_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail=_("webhook_not_found", locale))
    db.delete(row)
    db.commit()
    return Response(status_code=204)


# --- what a key reads -----------------------------------------------------------------------------------

def key_business_id(
    x_api_key: Optional[str] = Header(None, description="The salon's API key"),
    db: Session = Depends(deps.get_db),
    locale: str = Depends(deps.get_locale),
) -> int:
    row = salon_api_keys.resolve(db, x_api_key)
    if row is None:
        raise HTTPException(status_code=401, detail=_("api_key_invalid", locale))
    return row.business_id


def _page(query, limit: int, offset: int):
    return query.count(), query.limit(limit).offset(offset).all()


@integrations.get("/clients", response_model=IntegrationClientsOut, summary="The salon's clients (API key)")
@limiter.limit(INTEGRATION_LIMIT)
def integration_clients(request: Request, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                        business_id: int = Depends(key_business_id), db: Session = Depends(deps.get_db)):
    ids = db.query(ClientBusinessRelation.client_id).filter(ClientBusinessRelation.business_id == business_id)
    query = db.query(Client).filter(Client.id.in_(ids), Client.deleted_at.is_(None)).order_by(Client.id)
    total, rows = _page(query, limit, offset)
    items = [IntegrationClient(id=c.id, full_name=c.full_name, phone=c.contact_phone, email=c.contact_email,
                               created_at=c.created_at) for c in rows]
    return IntegrationClientsOut(total=total, limit=limit, offset=offset, items=items)


@integrations.get("/services", response_model=IntegrationServicesOut, summary="The salon's services (API key)")
@limiter.limit(INTEGRATION_LIMIT)
def integration_services(request: Request, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                         business_id: int = Depends(key_business_id), db: Session = Depends(deps.get_db)):
    query = db.query(Service).filter(Service.business_id == business_id, Service.deleted_at.is_(None)).order_by(Service.id)
    total, rows = _page(query, limit, offset)
    items = [IntegrationService(id=s.id, name=s.name, category=s.category, duration_minutes=s.duration_minutes,
                                price=s.price, is_active=bool(s.is_active)) for s in rows]
    return IntegrationServicesOut(total=total, limit=limit, offset=offset, items=items)


@integrations.get("/visits", response_model=IntegrationVisitsOut, summary="The salon's visits by start day, UTC (API key)")
@limiter.limit(INTEGRATION_LIMIT)
def integration_visits(request: Request, date_from: Optional[date] = Query(None), date_to: Optional[date] = Query(None),
                       limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                       business_id: int = Depends(key_business_id), db: Session = Depends(deps.get_db)):
    query = db.query(Visit).filter(Visit.business_id == business_id, Visit.deleted_at.is_(None))
    if date_from is not None:
        query = query.filter(Visit.date_start >= datetime.combine(date_from, time.min))
    if date_to is not None:
        query = query.filter(Visit.date_start < datetime.combine(date_to + timedelta(days=1), time.min))
    total, rows = _page(query.order_by(Visit.date_start, Visit.id), limit, offset)
    items = [IntegrationVisit(id=v.id, client_id=v.client_id, specialist_id=v.specialist_id, service_id=v.service_id,
                              service_name=v.service_name, start=v.date_start, end=v.date_end,
                              status=v.status or "planned", price=v.price, currency=v.currency_snapshot,
                              client_confirmed_at=v.client_confirmed_at) for v in rows]
    return IntegrationVisitsOut(total=total, limit=limit, offset=offset, items=items)
