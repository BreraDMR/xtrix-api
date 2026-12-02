"""The Xtrix service bot: staff link their Telegram chat; Telegram posts updates to the webhook."""
import hmac

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import telegram_bot
from app.api.core.i18n import _
from app.db.models.telegram_link import TelegramLink
from app.db.models.user import User
from app.schemas.telegram import TelegramLinkOut, TelegramStatusOut

router = APIRouter()


@router.get("/me", response_model=TelegramStatusOut)
def telegram_status(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user)):
    link = db.query(TelegramLink).filter(TelegramLink.user_id == current_user.id).first()
    return TelegramStatusOut(linked=link is not None, username=link.username if link else None,
                             linked_at=link.linked_at if link else None, bot_username=telegram_bot.bot_username())


@router.post("/link", response_model=TelegramLinkOut)
def telegram_link(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """A one-time link for the bot, good for 15 minutes; opening it in Telegram links that chat."""
    if telegram_bot.bot_username() is None:
        raise HTTPException(status_code=503, detail=_("telegram_bot_unavailable", locale))
    url, expires_at = telegram_bot.make_link(db, current_user)
    db.commit()
    return TelegramLinkOut(url=url, expires_at=expires_at)


@router.delete("/me", status_code=204, response_class=Response)
def telegram_unlink(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user)):
    db.query(TelegramLink).filter(TelegramLink.user_id == current_user.id).delete(synchronize_session=False)
    db.commit()
    return Response(status_code=204)


@router.post("/webhook", include_in_schema=False)
async def telegram_webhook(request: Request, db: Session = Depends(deps.get_db)):
    secret = telegram_bot.webhook_secret()
    if not secret:
        # no bot on this server: behave like there is no such endpoint
        raise HTTPException(status_code=404, detail="Not Found")
    given = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not hmac.compare_digest(given.encode(), secret.encode()):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    try:
        update = await request.json()
    except ValueError:
        update = None
    # Telegram resends whatever doesn't get a 2xx, so a strange update is answered and dropped
    telegram_bot.handle_update(db, update)
    db.commit()
    return {"ok": True}
