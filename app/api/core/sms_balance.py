"""SMS through the platform's own BulkGate account, paid from the salon's prepaid parts (XT-1229).

The parts of a message are taken and committed before the network call, in a session of their own: no lock is held
while BulkGate answers, and two workers can't spend the same part. A message that did not leave gives them back at
once, one the operator reports as undelivered when the report comes. The journal's unique keys make each charge and
each refund happen once, whatever is repeated.

A salon with its own verified SMS account sends through that one and its parts stay as they are.
"""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, aliased

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.notification_transport import (
    BulkGateConfig, BulkGateTransport, DeliveryResult, OutboundMessage, billed_parts, blocked_test_contact,
)
from app.db.models.business_channel_account import BusinessChannelAccount
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.sms_balance import SmsBalance, SmsLedger

PROVIDER = "platform_bulkgate"
# the packs are priced for Czech numbers; abroad one part can cost us more than the salon paid for it
SERVED_PREFIXES = ("+420",)
# longer than the worker's lease: past it a finished row is really finished
SETTLE_AFTER = timedelta(minutes=10)
SETTLE_WINDOW = timedelta(days=7)


def platform_ready() -> bool:
    return bool(settings.bulkgate_application_id and settings.bulkgate_application_token.get_secret_value())


def own_account(db: Session, business_id: int) -> bool:
    return db.execute(select(BusinessChannelAccount.id).where(
        BusinessChannelAccount.business_id == business_id, BusinessChannelAccount.channel == "sms",
        BusinessChannelAccount.status == "verified")).first() is not None


def parts_left(db: Session, business_id: int) -> int:
    return db.execute(select(SmsBalance.parts_left).where(SmsBalance.business_id == business_id)).scalar() or 0


def top_up(db: Session, business_id: int, kind: str, parts: int, **facts) -> bool:
    """Add parts with their journal row; False - this very purchase or gift is in already. The caller commits."""
    added = db.execute(pg_insert(SmsLedger).values(
        business_id=business_id, kind=kind, parts=parts, created_at=utcnow(), **facts,
    ).on_conflict_do_nothing().returning(SmsLedger.id)).first()
    if added is None:
        return False
    # a new level, so the owner is warned about this top-up anew
    fresh = {"low_warned_at": None, "empty_warned_at": None, "updated_at": utcnow()}
    db.execute(pg_insert(SmsBalance).values(
        business_id=business_id, parts_left=parts, full_level=parts, **fresh,
    ).on_conflict_do_update(index_elements=[SmsBalance.business_id], set_={
        "parts_left": SmsBalance.parts_left + parts, "full_level": SmsBalance.parts_left + parts, **fresh}))
    return True


def _open_charge(db: Session, outbox_id: int) -> Optional[SmsLedger]:
    """The message's charge that was neither used up by a refund nor followed by another one."""
    refund = aliased(SmsLedger)
    return db.execute(select(SmsLedger).where(
        SmsLedger.outbox_id == outbox_id, SmsLedger.kind == "spend",
        ~select(refund.id).where(refund.kind == "refund", refund.outbox_id == SmsLedger.outbox_id,
                                 refund.attempt == SmsLedger.attempt).exists(),
    ).order_by(SmsLedger.attempt.desc()).limit(1)).scalar_one_or_none()


def give_back(db: Session, outbox_id: int) -> bool:
    """Return the parts of the message's open charge, once. The caller commits."""
    charge = _open_charge(db, outbox_id)
    if charge is None:
        return False
    returned = db.execute(pg_insert(SmsLedger).values(
        business_id=charge.business_id, kind="refund", parts=-charge.parts, outbox_id=outbox_id,
        attempt=charge.attempt, created_at=utcnow(),
    ).on_conflict_do_nothing().returning(SmsLedger.id)).first()
    if returned is None:
        return False
    db.execute(update(SmsBalance).where(SmsBalance.business_id == charge.business_id).values(
        parts_left=SmsBalance.parts_left - charge.parts, updated_at=utcnow())
        .execution_options(synchronize_session=False))
    return True


def reserve(db: Session, business_id: int, outbox_id: int, parts: int) -> Optional[int]:
    """Take the parts of one message and commit; the number of the charge, or None when there is not enough."""
    with Session(bind=db.get_bind()) as own:
        charge = _open_charge(own, outbox_id)
        if charge is not None and charge.parts == -parts:
            # a worker charged this message and died before it knew the outcome: the same charge serves this try
            return charge.attempt
        if charge is not None:
            give_back(own, outbox_id)
        taken = own.execute(update(SmsBalance).where(
            SmsBalance.business_id == business_id, SmsBalance.parts_left >= parts,
        ).values(parts_left=SmsBalance.parts_left - parts, updated_at=utcnow())
            .execution_options(synchronize_session=False)).rowcount
        if not taken:
            own.commit()
            return None
        attempt = (own.execute(select(func.max(SmsLedger.attempt)).where(
            SmsLedger.outbox_id == outbox_id, SmsLedger.kind == "spend")).scalar() or 0) + 1
        own.add(SmsLedger(business_id=business_id, kind="spend", parts=-parts, outbox_id=outbox_id, attempt=attempt))
        own.commit()
        return attempt


class PlatformSms:
    """One outbox row through the platform's account: charge, send, give back what did not leave."""

    name = PROVIDER

    def __init__(self, db: Session, row: NotificationOutbox) -> None:
        self._db, self._business_id, self._outbox_id = db, row.business_id, row.id

    def send(self, message: OutboundMessage) -> DeliveryResult:
        blocked = blocked_test_contact(message, self.name)
        if blocked:
            return blocked
        if not message.recipient.startswith("+"):
            # old cards keep local numbers; read as an international one it is a stranger's phone abroad
            return DeliveryResult("skipped", self.name, error="sms_number_not_international")
        if not message.recipient.startswith(SERVED_PREFIXES):
            return DeliveryResult("skipped", self.name, error="sms_country_not_served")
        if reserve(self._db, self._business_id, self._outbox_id, billed_parts(message.text)) is None:
            return DeliveryResult("skipped", self.name, error="sms_balance_empty")
        config = BulkGateConfig(settings.bulkgate_application_id, settings.bulkgate_application_token.get_secret_value(),
                                settings.bulkgate_sender.strip())
        result = None
        try:
            result = BulkGateTransport(config, name=self.name).send(message)
        finally:
            if result is None or result.status != "sent":
                with Session(bind=self._db.get_bind()) as own:
                    give_back(own, self._outbox_id)
                    own.commit()
        return result


def settle_dropped(db: Session, now: datetime) -> int:
    """Parts taken by a worker that died, for messages nobody will send any more. The caller commits."""
    refund = aliased(SmsLedger)
    ids = db.execute(select(SmsLedger.outbox_id).join(
        NotificationOutbox, NotificationOutbox.id == SmsLedger.outbox_id).where(
        SmsLedger.kind == "spend", SmsLedger.created_at >= now - SETTLE_WINDOW,
        NotificationOutbox.status.in_(("failed", "cancelled", "skipped")),
        NotificationOutbox.provider_message_id.is_(None), NotificationOutbox.updated_at < now - SETTLE_AFTER,
        ~select(refund.id).where(refund.kind == "refund", refund.outbox_id == SmsLedger.outbox_id,
                                 refund.attempt == SmsLedger.attempt).exists(),
    ).distinct()).scalars().all()
    return sum(give_back(db, outbox_id) for outbox_id in ids)


def spent(db: Session, business_id: int, since: datetime) -> int:
    """Parts really used since then: charges less what came back."""
    total = db.execute(select(func.coalesce(func.sum(SmsLedger.parts), 0)).where(
        SmsLedger.business_id == business_id, SmsLedger.kind.in_(("spend", "refund")),
        SmsLedger.created_at >= since)).scalar()
    return max(0, -int(total or 0))
