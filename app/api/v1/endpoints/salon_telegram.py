"""Webhooks of salons' own Telegram bots (C2)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import salon_telegram
from app.api.core.i18n import _
from app.db.models.business_channel_account import BusinessChannelAccount

router = APIRouter()


@router.post("/salons/{channel_account_id}/webhook", include_in_schema=False)
async def salon_bot_webhook(channel_account_id: int, request: Request, db: Session = Depends(deps.get_db)):
    account = db.get(BusinessChannelAccount, channel_account_id)
    if account is None or account.channel != "telegram" or not account.webhook_secret_hash:
        raise HTTPException(status_code=404, detail="Not Found")
    if not salon_telegram.secret_matches(account, request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    try:
        update = await request.json()
    except ValueError:
        update = None
    # Telegram resends whatever doesn't get a 2xx, so a strange update is answered and dropped
    answer = salon_telegram.handle_update(db, account, update)
    db.commit()
    return answer or {"ok": True}
