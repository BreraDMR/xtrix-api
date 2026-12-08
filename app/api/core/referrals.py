"""Referrals (I6b, decided 08.12 by the default answer).

Staff note which client of the salon brought a new one. When the friend's first visit is completed, the
client who brought them gets the program's referral cashback (a fixed amount in the salon currency; cashback
and hybrid programs only) - one reward per friend and salon, as an `earned` row without a visit, so the
friend's visit and its settlement stay the friend's. The friend gets an ordinary promo code, nothing special.
"""
from datetime import datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.logger import logger
from app.api.crud import crud_loyalty
from app.db.models.business import Business
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.visit import Visit
from app.schemas.limits import ISO_4217

CASHBACK_PROGRAMS = ("cashback", "hybrid")


def _relation(db: Session, client_id: int, business_id: int, *, lock: bool = False) -> ClientBusinessRelation:
    db.execute(insert(ClientBusinessRelation).values(client_id=client_id, business_id=business_id, loyalty_points=0.0,
                                                     loyalty_cashback=0.0).on_conflict_do_nothing(
        index_elements=["client_id", "business_id"]))
    query = db.query(ClientBusinessRelation).filter_by(client_id=client_id, business_id=business_id)
    return (query.populate_existing().with_for_update() if lock else query).one()


def _came_before(db: Session, client_id: int, business_id: int) -> bool:
    return db.query(Visit.id).filter(Visit.client_id == client_id, Visit.business_id == business_id,
                                     Visit.status == "completed", Visit.deleted_at.is_(None)).first() is not None


def set_referrer(db: Session, business_id: int, friend_id: int, host_id: int | None, locale: str) -> dict:
    """The caller checked both clients are the user's to see in this salon."""
    if host_id == friend_id:
        raise HTTPException(status_code=422, detail=_("referral_self", locale))
    relation = _relation(db, friend_id, business_id, lock=True)
    if relation.referral_rewarded_at is not None:
        db.rollback()
        raise HTTPException(status_code=409, detail=_("referral_already_rewarded", locale))
    if host_id is not None and _came_before(db, friend_id, business_id):
        db.rollback()
        raise HTTPException(status_code=409, detail=_("referral_friend_came_before", locale))
    relation.referred_by_client_id = host_id
    db.commit()
    return view(db, business_id, friend_id)


def view(db: Session, business_id: int, client_id: int) -> dict:
    own = db.query(ClientBusinessRelation.referred_by_client_id).filter_by(
        client_id=client_id, business_id=business_id).scalar()
    host = db.query(Client.id, Client.full_name).filter(Client.id == own).one_or_none() if own else None
    friends = (db.query(Client.id, Client.full_name, ClientBusinessRelation.referral_rewarded_at)
               .join(ClientBusinessRelation, ClientBusinessRelation.client_id == Client.id)
               .filter(ClientBusinessRelation.business_id == business_id,
                       ClientBusinessRelation.referred_by_client_id == client_id, Client.deleted_at.is_(None))
               .order_by(Client.id).all())
    return {"referred_by": {"id": host.id, "full_name": host.full_name} if host else None,
            "friends": [{"id": f.id, "full_name": f.full_name, "rewarded_at": f.referral_rewarded_at} for f in friends]}


def reward_on_completion(db: Session, visit: Visit, now: datetime | None = None) -> None:
    """Pay the host of a referred client whose visit was just completed - once per friend and salon."""
    if not visit.business_id or not visit.client_id:
        return
    relation = db.query(ClientBusinessRelation).filter_by(client_id=visit.client_id, business_id=visit.business_id
                                                          ).populate_existing().with_for_update().one_or_none()
    if relation is None or relation.referred_by_client_id is None or relation.referral_rewarded_at is not None:
        db.rollback()
        return
    program = crud_loyalty.lock_loyalty_program(db, visit.business_id)
    amount = Decimal(str(program.referral_cashback)) if program is not None and program.referral_cashback else Decimal(0)
    currency = db.query(Business.currency).filter(Business.id == visit.business_id).scalar()
    if (program is None or not program.is_active or program.program_type not in CASHBACK_PROGRAMS or amount <= 0
            or currency not in ISO_4217):
        db.rollback()
        return
    host = relation.referred_by_client_id
    relation.referral_rewarded_at = now or utcnow()
    crud_loyalty.create_loyalty_transaction(
        db, client_id=host, business_id=visit.business_id, transaction_type="earned", points_amount=0.0,
        cashback_amount=amount, program_id=program.id, description=f"Referral reward: client #{visit.client_id}",
        cashback_currency=currency, referral_client_id=visit.client_id)
    logger.info(f"Referral reward: host={host}, friend={visit.client_id}, business={visit.business_id}")
