"""Which way each kind of client message goes in one salon (XT-1228).

free - e-mail and the salon's bot; sms_backup / whatsapp_backup - the same, and the paid channel when they did not
reach the client; sms / whatsapp - the paid channel first, the free ones when it did not get there; off - nothing.
The choice lives in business_features under `message_routes`. A kind the owner never touched follows the older
channel chain while that is switched on (LEGACY), stays free where the owner switched the chain off, and takes the
default otherwise. How a message moves between channels is channel_chain's business.
"""
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.core.config import settings
from app.db.models.business_feature import BusinessFeature

FEATURE = "message_routes"
CHAIN_FEATURE = "channel_chain"
LEGACY = "legacy"
FREE, OFF = "free", "off"
VISIT_KINDS = ("booking_created", "booking_reminder", "booking_changed", "booking_cancelled")
WAITLIST_KIND = "waitlist_offer"
# the paid channel of a route
CHANNEL = {"sms_backup": "sms", "sms": "sms", "whatsapp_backup": "whatsapp", "whatsapp": "whatsapp"}
# the paid channel goes before the free ones
PAID_FIRST = frozenset({"sms", "whatsapp"})

_VISIT_ROUTES = (FREE, "sms_backup", "sms", "whatsapp_backup", "whatsapp", OFF)
ROUTES: dict[str, tuple[str, ...]] = {**{kind: _VISIT_ROUTES for kind in VISIT_KINDS}, WAITLIST_KIND: (FREE, "sms", OFF)}
DEFAULTS = {"booking_created": FREE, "booking_reminder": "sms_backup", "booking_changed": "sms_backup",
            "booking_cancelled": "sms_backup", WAITLIST_KIND: FREE}


@dataclass(frozen=True)
class Choices:
    """What the salon stored: its routes and, for kinds without one, what the older chain says."""
    routes: dict[str, str]
    # the feature itself switched off: every message goes the free way
    off: bool
    # None - the salon never had a chain
    chain_enabled: Optional[bool]
    chain: tuple[str, ...]

    def route(self, kind: str) -> str:
        if kind not in ROUTES or self.off:
            return FREE
        chosen = self.routes.get(kind)
        if chosen in ROUTES[kind]:
            return chosen
        if kind in VISIT_KINDS and self.chain_enabled is not None:
            return LEGACY if self.chain_enabled else FREE
        return DEFAULTS[kind]

    def shown(self, kind: str) -> str:
        """The route for the owner's eyes: a chain reads as "when it did not reach", by its first channel."""
        route = self.route(kind)
        if route != LEGACY:
            return route
        return f"{self.chain[0]}_backup" if self.chain else FREE


def choices(db: Session, business_id: int) -> Choices:
    rows = {row.key: row for row in db.execute(select(BusinessFeature).where(
        BusinessFeature.business_id == business_id, BusinessFeature.key.in_((FEATURE, CHAIN_FEATURE)))).scalars()}
    own, chain = rows.get(FEATURE), rows.get(CHAIN_FEATURE)
    listed = (chain.config or {}).get("channels") if chain else None
    return Choices(routes=dict((own.config or {}).get("routes") or {}) if own else {}, off=bool(own and not own.enabled),
                   chain_enabled=bool(chain.enabled) if chain else None,
                   chain=tuple(c for c in listed or () if c in ("whatsapp", "sms")))


def route_of(db: Session, business_id: Optional[int], kind: str) -> str:
    if business_id is None or kind not in ROUTES:
        return FREE
    return choices(db, business_id).route(kind)


def is_off(db: Session, business_id: Optional[int], kind: str) -> bool:
    return route_of(db, business_id, kind) == OFF


def save(db: Session, business_id: int, routes: dict[str, str]) -> None:
    """Change only the given kinds; the caller commits."""
    row = db.get(BusinessFeature, (business_id, FEATURE))
    if row is None:
        row = BusinessFeature(business_id=business_id, key=FEATURE, enabled=True, config={})
        db.add(row)
    row.enabled = True
    # a new dict, so the JSON column sees the change
    row.config = {**(row.config or {}), "routes": {**((row.config or {}).get("routes") or {}), **routes}}
    db.flush()


def delivery_open(channel: str) -> bool:
    """Whether this installation lets the paid channel send visit messages at all."""
    return settings.channel_chain_delivery_enabled and settings.channel_open(channel)
