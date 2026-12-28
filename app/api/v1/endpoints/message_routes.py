"""The owner picks how each kind of client message reaches the client (XT-1228)."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import channel_chain, message_forecast, message_routes, notification_scheduler
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.messaging_catalog import get_messaging_catalog
from app.api.v1.endpoints.salon_exit import _salon
from app.db.models.business import Business
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.user import User
from app.schemas.message_route import MessageRouteOptionOut, MessageRouteOut, MessageRoutesIn, MessageRoutesOut

router = APIRouter()


def _option(route: str, available: list[str]) -> MessageRouteOptionOut:
    channel = message_routes.CHANNEL.get(route)
    reason: Optional[str] = None
    if channel == "sms" and not message_routes.delivery_open("sms"):
        reason = "sms_delivery_off"
    elif channel is not None and channel not in available:
        reason = "sms_no_credit" if channel == "sms" else "whatsapp_not_connected"
    ready = channel is None or (channel in available and message_routes.delivery_open(channel))
    return MessageRouteOptionOut(route=route, available=ready, reason=reason)


def _out(db: Session, business: Business) -> MessageRoutesOut:
    chosen = message_routes.choices(db, business.id)
    available = channel_chain.available(db, business.id)
    counts = message_forecast.last_month(db, business)
    items = []
    for kind in get_messaging_catalog().kinds:
        routes = message_routes.ROUTES.get(kind.kind, ())
        count = counts.get(kind.kind, message_forecast.Count())
        items.append(MessageRouteOut(
            kind=kind.kind, purpose=kind.purpose, editable=bool(routes), channels=kind.channels,
            route=chosen.shown(kind.kind) if routes else None, options=[_option(route, available) for route in routes],
            messages_30d=count.messages, unreachable_30d=count.unreachable))
    return MessageRoutesOut(items=items)


@router.get("/message-routes", response_model=MessageRoutesOut, summary="How each client message is sent (XT-1228)")
def get_message_routes(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    return _out(db, _salon(db, current_user, locale))


@router.put("/message-routes", response_model=MessageRoutesOut, summary="Change how client messages are sent (XT-1228)",
            responses={409: {"description": "WhatsApp chosen without a verified account "
                                            "(`channel_chain_account_missing`)."}})
def put_message_routes(
    payload: MessageRoutesIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """A route with SMS can be saved before any SMS are bought: until then its messages go the free way."""
    business = _salon(db, current_user, locale)
    routes = payload.routes.model_dump(exclude_unset=True)
    current = message_routes.choices(db, business.id)
    asks_whatsapp = any(message_routes.CHANNEL.get(route) == "whatsapp" and current.shown(kind) != route
                        for kind, route in routes.items())
    if asks_whatsapp and "whatsapp" not in channel_chain.available(db, business.id):
        raise HTTPException(status_code=409, detail={"code": "channel_chain_account_missing", "channels": ["whatsapp"],
                                                     "message": _("channel_chain_account_missing", locale)})
    message_routes.save(db, business.id, routes)
    off = [kind for kind, route in routes.items() if route == message_routes.OFF]
    if off:
        # a push on the visitor's phone is their own choice, so it stays
        db.query(NotificationOutbox).filter(
            NotificationOutbox.business_id == business.id, NotificationOutbox.kind.in_(off),
            NotificationOutbox.status == "pending",
            NotificationOutbox.channel.in_(("email", "telegram") + channel_chain.CHANNELS),
        ).update({NotificationOutbox.status: "cancelled", NotificationOutbox.last_error: "message_off",
                  NotificationOutbox.updated_at: utcnow()}, synchronize_session=False)
    db.commit()
    notification_scheduler.sync_business_reminders(db, business.id)
    return _out(db, business)
