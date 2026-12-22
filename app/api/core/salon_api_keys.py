"""R22: the salon's read-only API keys. Only a SHA-256 of the key is stored; the owner sees the key once."""
import hashlib
import secrets
from datetime import timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.db.models.salon_api import SalonApiKey

PREFIX = "xk_"
MAX_KEYS = 10
# last_used_at is a hint for the owner, not an audit log: one write a minute per key is enough
_TOUCH_EVERY = timedelta(minutes=1)


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def issue(db: Session, business_id: int, name: str, user_id: Optional[int]) -> tuple[SalonApiKey, str]:
    raw = PREFIX + secrets.token_urlsafe(32)
    row = SalonApiKey(business_id=business_id, name=name, prefix=raw[:11], key_hash=_hash(raw),
                      created_by=user_id, created_at=utcnow())
    db.add(row)
    db.flush()
    return row, raw


def active(db: Session, business_id: int):
    return db.query(SalonApiKey).filter(SalonApiKey.business_id == business_id, SalonApiKey.revoked_at.is_(None))


def resolve(db: Session, raw: Optional[str]) -> Optional[SalonApiKey]:
    """The live key behind the header, or None."""
    if not raw or not raw.startswith(PREFIX) or len(raw) > 100:
        return None
    row = db.query(SalonApiKey).filter(SalonApiKey.key_hash == _hash(raw), SalonApiKey.revoked_at.is_(None)).first()
    if row is None:
        return None
    now = utcnow()
    if row.last_used_at is None or now - row.last_used_at >= _TOUCH_EVERY:
        row.last_used_at = now
        db.commit()
    return row
