"""A salon owner plugs in the salon's own SMTP, Twilio number, Telegram bot (C1) or Instagram account (C12)."""
from dataclasses import asdict
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import bulkgate_reports, channel_accounts, instagram_direct, salon_telegram, twilio_webhooks
from app.api.core.config import settings
from app.api.core.i18n import _
from app.api.core.permissions import require_business_id
from app.api.middleware.rate_limit import SENSITIVE_LIMIT, limiter
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.user import User
from app.api.core.notification_transport import DeliveryResult, OutboundMessage, get_notification_transport
from app.db.models.business import Business
from app.schemas.channel_account import (
    ChannelAccountIn, ChannelAccountOut, ChannelAccountsOut, ChannelAccountTestOut, ChannelProviderOut,
    WhatsAppTemplatesIn,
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
                             last_error=row.last_error,
                             delivery_report_url=(bulkgate_reports.report_url(row) or twilio_webhooks.webhook_url(row)
                                                  or instagram_direct.webhook_url(row)),
                             webhook_verify_token=instagram_direct.verify_token(row),
                             telegram_business=(salon_telegram.business_of(row) if row.channel == "telegram" else None),
                             whatsapp_templates=(row.options or {}).get("whatsapp_templates") if row.channel == "whatsapp" else None)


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


def _own_account(db: Session, business_id: int, channel_account_id: int, locale: str) -> BusinessChannelAccount:
    row = db.execute(select(BusinessChannelAccount).where(
        BusinessChannelAccount.id == channel_account_id, BusinessChannelAccount.business_id == business_id,
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=_("channel_account_not_found", locale))
    return row


def _check_bot(row: BusinessChannelAccount) -> DeliveryResult:
    platform = get_notification_transport()
    # capture and the pilot switch-off: no call to Telegram at all
    if platform.name == "capture":
        return DeliveryResult("captured", platform.name)
    if platform.name != "live" or not settings.channel_open("telegram"):
        return DeliveryResult("skipped", platform.name, error="pilot_delivery_disabled")
    return salon_telegram.verify(row)


def _check_instagram(row: BusinessChannelAccount) -> DeliveryResult:
    platform = get_notification_transport()
    if platform.name == "capture":
        return DeliveryResult("captured", platform.name)
    if platform.name != "live" or not settings.channel_open("instagram"):
        return DeliveryResult("skipped", platform.name, error="pilot_delivery_disabled")
    try:
        credentials = channel_accounts.credentials_of(row)
    except channel_accounts.ChannelKeysUnavailable:
        return DeliveryResult("failed", row.provider, error="channel_keys_unavailable")
    return instagram_direct.check_account(row, credentials)


def _send_test(db: Session, row: BusinessChannelAccount, owner: User, locale: str) -> DeliveryResult:
    if row.channel == "telegram":
        # a bot can't write to the owner first; the test is Telegram confirming the bot and its webhook
        return _check_bot(row)
    if row.channel == "instagram":
        # Instagram never lets a business write first; the test is Meta confirming the token is this account's
        return _check_instagram(row)
    recipient = owner.email if row.channel == "email" else owner.phone
    if not recipient:
        return DeliveryResult("skipped", row.provider, error="owner_has_no_contact")
    message = OutboundMessage(channel=row.channel, recipient=recipient, subject=_("channel_test_subject", locale),
                              text=_("channel_test_text", locale))
    platform = get_notification_transport()
    # capture and the pilot switch-off answer for the salon's account too
    if platform.name != "live":
        return platform.send(message)
    if not settings.channel_open(row.channel):
        return DeliveryResult("skipped", platform.name, error="pilot_delivery_disabled")
    business = db.get(Business, row.business_id)
    try:
        transport = channel_accounts.transport_of(row, business.name if business else "")
    except channel_accounts.ChannelKeysUnavailable:
        return DeliveryResult("failed", row.provider, error="channel_keys_unavailable")
    if transport is None:
        return DeliveryResult("skipped", row.provider, error="unsupported_channel")
    return transport.send(message)


@router.post("/accounts/{channel_account_id}/test", response_model=ChannelAccountTestOut)
@limiter.limit(SENSITIVE_LIMIT)
def test_account(
    request: Request,
    channel_account_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """A test message to the owner's own email or phone; only a real send verifies the account."""
    business_id = _owned_business_id(db, current_user, locale)
    row = _own_account(db, business_id, channel_account_id, locale)
    result = _send_test(db, row, current_user, locale)
    if result.status == "sent":
        row.status, row.last_error = "verified", None
    elif result.status == "failed":
        row.status, row.last_error = "failed", (result.error or "failed")[:255]
    db.commit()
    db.refresh(row)
    return ChannelAccountTestOut(result=result.status, error=result.error, account=_out(row))


@router.delete("/accounts/{channel_account_id}", status_code=204)
def delete_account(
    channel_account_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = _owned_business_id(db, current_user, locale)
    db.delete(_own_account(db, business_id, channel_account_id, locale))
    db.commit()
    return Response(status_code=204)


@router.put("/accounts/{channel_account_id}/whatsapp-templates", response_model=ChannelAccountOut,
            summary="The salon's approved WhatsApp templates per notification kind (C6, Twilio)")
def save_whatsapp_templates(
    channel_account_id: int,
    payload: WhatsAppTemplatesIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = _owned_business_id(db, current_user, locale)
    row = _own_account(db, business_id, channel_account_id, locale)
    if row.channel != "whatsapp" or row.provider != "twilio":
        raise HTTPException(status_code=409, detail={"code": "whatsapp_templates_twilio_only",
                                                     "message": _("whatsapp_templates_twilio_only", locale)})
    templates = {kind: template.model_dump() for kind, template in payload.templates.items()}
    # a new dict, so the JSON column sees the change
    row.options = {**(row.options or {}), "whatsapp_templates": templates}
    db.commit()
    db.refresh(row)
    return _out(row)


@router.post("/accounts/{channel_account_id}/telegram-business/accept", response_model=ChannelAccountOut,
             summary="Accept the Telegram Business connection of the owner's own account (C11)")
def accept_telegram_business(
    channel_account_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = _owned_business_id(db, current_user, locale)
    row = _own_account(db, business_id, channel_account_id, locale)
    if row.channel != "telegram" or not salon_telegram.accept_business(row):
        raise HTTPException(status_code=409, detail={"code": "telegram_business_not_pending",
                                                     "message": _("telegram_business_not_pending", locale)})
    db.commit()
    db.refresh(row)
    return _out(row)


@router.delete("/accounts/{channel_account_id}/telegram-business", status_code=204,
               summary="Forget the Telegram Business connection (C11); it stays connected in Telegram until removed there")
def forget_telegram_business(
    channel_account_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = _owned_business_id(db, current_user, locale)
    row = _own_account(db, business_id, channel_account_id, locale)
    salon_telegram.forget_business(row)
    db.commit()
    return Response(status_code=204)
