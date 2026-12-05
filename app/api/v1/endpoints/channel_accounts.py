"""A salon owner plugs in the salon's own SMTP, Twilio number or Telegram bot (C1)."""
from dataclasses import asdict
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import channel_accounts
from app.api.core.i18n import _
from app.api.core.permissions import require_business_id
from app.api.middleware.rate_limit import SENSITIVE_LIMIT, limiter
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.user import User
from app.schemas.channel_account import (
    ChannelAccountIn, ChannelAccountOut, ChannelAccountsOut, ChannelProviderOut,
)

router = APIRouter()
logger = logging.getLogger(__name__)


def _owned_business_id(db: Session, user: User, locale: str) -> int:
    # the salon's keys: only its owner, not staff and not platform admins
    if user.role != "business_owner":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return require_business_id(user, db, locale)


def _out(row: BusinessChannelAccount) -> ChannelAccountOut:
    return ChannelAccountOut(id=row.id, channel=row.channel, provider=row.provider, sender=row.sender,
                             status=row.status, credential_fields=channel_accounts.credential_fields(row),
                             last_error=row.last_error)


@router.get("/providers", response_model=list[ChannelProviderOut])
def list_providers(current_user: User = Depends(deps.get_current_user)):
    """What a salon can plug in, the keys each provider needs and what its channel allows."""
    return [ChannelProviderOut(channel=p.channel, provider=p.provider, credential_fields=list(p.credential_fields),
                               capabilities=asdict(p.capabilities)) for p in channel_accounts.PROVIDERS]


@router.get("/accounts", response_model=ChannelAccountsOut)
def list_accounts(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = _owned_business_id(db, current_user, locale)
    return ChannelAccountsOut(keys_available=channel_accounts.keys_available(),
                              accounts=[_out(row) for row in channel_accounts.accounts_of(db, business_id)])


@router.put("/accounts", response_model=ChannelAccountOut)
@limiter.limit(SENSITIVE_LIMIT)
def save_account(
    request: Request,
    payload: ChannelAccountIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Store or replace the salon's account for this channel; the keys are encrypted first."""
    business_id = _owned_business_id(db, current_user, locale)
    spec = channel_accounts.provider_for(payload.channel, payload.provider)
    try:
        row = channel_accounts.save(db, business_id, spec, payload.sender, payload.credentials)
    except channel_accounts.ChannelKeysUnavailable:
        db.rollback()
        logger.error("Channel keys can't be saved: CHANNEL_ACCOUNT_KEYS is not usable")
        raise HTTPException(status_code=503, detail=_("channel_keys_unavailable", locale))
    db.commit()
    db.refresh(row)
    return _out(row)


@router.delete("/accounts/{channel_account_id}", status_code=204)
def delete_account(
    channel_account_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = _owned_business_id(db, current_user, locale)
    row = db.execute(select(BusinessChannelAccount).where(
        BusinessChannelAccount.id == channel_account_id, BusinessChannelAccount.business_id == business_id,
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=_("channel_account_not_found", locale))
    db.delete(row)
    db.commit()
    return Response(status_code=204)
