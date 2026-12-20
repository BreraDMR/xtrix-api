"""The Xtrix service bot: staff link their Telegram chat; Telegram posts updates to the webhook."""
import hmac

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import notification_worker, telegram_bot
from app.api.core.i18n import _
from app.db.models.telegram_link import TelegramLink
from app.db.models.user import User
from app.api.middleware.rate_limit import SENSITIVE_LIMIT, limiter
from app.schemas.telegram import TelegramLinkOut, TelegramLoginCodesIn, TelegramLoginCodesOut, TelegramStatusOut

router = APIRouter()


@router.get("/me", response_model=TelegramStatusOut)
def telegram_status(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user)):
    link = db.query(TelegramLink).filter(TelegramLink.user_id == current_user.id).first()
    return TelegramStatusOut(linked=link is not None, username=link.username if link else None,
                             linked_at=link.linked_at if link else None, bot_username=telegram_bot.bot_username(),
                             login_codes=bool(link and link.login_codes))


@router.post("/link", response_model=TelegramLinkOut)
def telegram_link(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """A one-time link for the bot, good for 15 minutes; opening it in Telegram links that chat."""
    if telegram_bot.bot_username() is None:
        raise HTTPException(status_code=503, detail=_("telegram_bot_unavailable", locale))
    link = telegram_bot.link_of(db, current_user.id)
    if link is not None and link.login_codes:
        # a new chat would take the second factor with it; turning codes off needs a code from this chat
        raise HTTPException(status_code=409, detail=_("telegram_login_codes_on", locale))
    url, expires_at = telegram_bot.make_link(db, current_user)
    db.commit()
    return TelegramLinkOut(url=url, expires_at=expires_at)


@router.delete("/me", status_code=204, response_class=Response)
def telegram_unlink(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    link = telegram_bot.link_of(db, current_user.id, for_update=True)
    if link is not None and link.login_codes:
        raise HTTPException(status_code=409, detail=_("telegram_login_codes_on", locale))
    db.query(TelegramLink).filter(TelegramLink.user_id == current_user.id).delete(synchronize_session=False)
    db.commit()
    return Response(status_code=204)


@router.post("/2fa/code", status_code=202, response_class=Response)
@limiter.limit(SENSITIVE_LIMIT)
def telegram_settings_code(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Send a code to the linked chat; turning login codes on or off asks for it."""
    link = telegram_bot.link_of(db, current_user.id)
    if link is None:
        raise HTTPException(status_code=409, detail=_("telegram_not_linked", locale))
    key = telegram_bot.queue_code(db, link, "setup")
    db.commit()
    if key:
        background_tasks.add_task(notification_worker.deliver_detached, [key])
    return Response(status_code=202)


@router.put("/2fa", response_model=TelegramLoginCodesOut)
@limiter.limit(SENSITIVE_LIMIT)
def telegram_login_codes(
    request: Request,
    body: TelegramLoginCodesIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Turn the login code on or off. Both ways need a fresh code from the bot: a stolen session alone
    can neither drop the second factor nor point it at a chat nobody reads."""
    link = telegram_bot.link_of(db, current_user.id, for_update=True)
    if link is None:
        raise HTTPException(status_code=409, detail=_("telegram_not_linked", locale))
    if not telegram_bot.check_code(db, current_user.id, "setup", body.code):
        db.commit()  # the failed try counts
        raise HTTPException(status_code=400, detail=_("telegram_code_invalid", locale))
    link.login_codes = body.enabled
    db.commit()
    return TelegramLoginCodesOut(login_codes=link.login_codes)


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
    answer = telegram_bot.handle_update(db, update)
    db.commit()
    # a Bot API call in the answer is run by Telegram itself (answering a button press)
    return answer or {"ok": True}
