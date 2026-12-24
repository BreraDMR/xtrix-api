"""The salon's channel chain for visit messages (C4): which of its own channels a message falls back to."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import channel_chain
from app.api.core.config import settings
from app.api.core.i18n import _
from app.api.v1.endpoints.salon_exit import _salon
from app.db.models.user import User
from app.schemas.channel_chain import ChannelChainIn, ChannelChainOut

router = APIRouter()


def _out(db: Session, business_id: int) -> ChannelChainOut:
    enabled, channels = channel_chain.setting(db, business_id)
    return ChannelChainOut(enabled=enabled, channels=channels, available=channel_chain.available(db, business_id),
                           delivery_enabled=settings.channel_chain_delivery_enabled)


@router.get("/channel-chain", response_model=ChannelChainOut, summary="The salon's channel chain (C4)")
def get_channel_chain(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    return _out(db, _salon(db, current_user, locale).id)


@router.put("/channel-chain", response_model=ChannelChainOut, summary="Set the salon's channel chain (C4)")
def put_channel_chain(
    payload: ChannelChainIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business = _salon(db, current_user, locale)
    missing = [c for c in payload.channels if c not in channel_chain.available(db, business.id)]
    if missing:
        raise HTTPException(status_code=409, detail={"code": "channel_chain_account_missing", "channels": missing,
                                                     "message": _("channel_chain_account_missing", locale)})
    channel_chain.save(db, business.id, payload.enabled, payload.channels)
    db.commit()
    return _out(db, business.id)
