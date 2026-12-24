"""Meta's webhook for a salon's own Instagram account (C12): the address check and incoming Direct messages."""
import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import channel_accounts, instagram_direct
from app.db.models.business_channel_account import BusinessChannelAccount

router = APIRouter()


def _account(db: Session, channel_account_id: int, token: str) -> BusinessChannelAccount:
    account = db.get(BusinessChannelAccount, channel_account_id)
    if account is None or account.provider != instagram_direct.PROVIDER \
            or not instagram_direct.token_matches(account.id, token):
        raise HTTPException(status_code=404, detail="Not Found")
    return account


@router.get("/{channel_account_id}/{token}", include_in_schema=False)
def instagram_webhook_check(channel_account_id: int, token: str, request: Request, db: Session = Depends(deps.get_db)):
    account = _account(db, channel_account_id, token)
    params = request.query_params
    if params.get("hub.mode") != "subscribe" or not instagram_direct.verify_token_matches(
            account.id, params.get("hub.verify_token", "")):
        raise HTTPException(status_code=403, detail="Forbidden")
    return Response(content=params.get("hub.challenge", ""), media_type="text/plain")


@router.post("/{channel_account_id}/{token}", include_in_schema=False)
async def instagram_webhook(channel_account_id: int, token: str, request: Request, db: Session = Depends(deps.get_db)):
    account = _account(db, channel_account_id, token)
    body = await request.body()
    try:
        credentials = channel_accounts.credentials_of(account)
    except channel_accounts.ChannelKeysUnavailable:
        raise HTTPException(status_code=503, detail="Unavailable") from None
    if not instagram_direct.signature_valid(credentials["app_secret"], body,
                                            request.headers.get("X-Hub-Signature-256", "")):
        raise HTTPException(status_code=403, detail="Forbidden")
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    instagram_direct.handle(db, account, payload)
    db.commit()
    # Meta only needs a 200; it retries anything else
    return Response(status_code=200)
