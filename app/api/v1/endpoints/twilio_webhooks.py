"""Twilio's webhook for a salon's own account (C6): incoming WhatsApp and status callbacks."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import channel_accounts, twilio_webhooks
from app.db.models.business_channel_account import BusinessChannelAccount

router = APIRouter()
# an empty TwiML answer: no automatic reply
_EMPTY = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'


@router.post("/{channel_account_id}/{token}", include_in_schema=False)
async def twilio_webhook(channel_account_id: int, token: str, request: Request, db: Session = Depends(deps.get_db)):
    account = db.get(BusinessChannelAccount, channel_account_id)
    if account is None or account.provider != "twilio" or not twilio_webhooks.token_matches(account.id, token):
        raise HTTPException(status_code=404, detail="Not Found")
    fields = {key: str(value) for key, value in (await request.form()).items()}
    try:
        credentials = channel_accounts.credentials_of(account)
    except channel_accounts.ChannelKeysUnavailable:
        raise HTTPException(status_code=503, detail="Unavailable") from None
    url = twilio_webhooks.webhook_url(account)
    if not url or not twilio_webhooks.signature_valid(credentials["auth_token"], url, fields,
                                                      request.headers.get("X-Twilio-Signature", "")):
        raise HTTPException(status_code=403, detail="Forbidden")
    twilio_webhooks.handle(db, account, fields, credentials["account_sid"])
    db.commit()
    return Response(content=_EMPTY, media_type="text/xml")
