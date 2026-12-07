"""A specialist's visits as an ICS calendar link (H2).

The link is the only key: a random token in the path, only its sha256 in the database. The user makes,
rotates or revokes their own link. Events carry the service and the time; never the client's name or
contacts - the feed is read by Google or Apple calendars outside Xtrix.
"""
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.i18n import _
from app.api.middleware.rate_limit import PUBLIC_BOOKING_READ_LIMIT, limiter
from app.db.models.calendar_feed import CalendarFeed
from app.db.models.user import User
from app.db.models.visit import Visit
from app.schemas.datetimes import UtcDatetime

router = APIRouter()
public_router = APIRouter()
staff = deps.role_required("admin", "business_owner", "specialist", "employee")
PAST, AHEAD = timedelta(days=30), timedelta(days=180)


class CalendarFeedOut(BaseModel):
    active: bool
    created_at: Optional[UtcDatetime] = None


class CalendarFeedLinkOut(BaseModel):
    url: str


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _url(token: str) -> str:
    # the API's own public address (webhooks use the same); a relative path if it isn't set
    base = (settings.public_api_url or "").rstrip("/")
    return f"{base}/public/calendar/{token}.ics"


@router.get("", response_model=CalendarFeedOut, summary="Is my calendar link on")
def my_feed(db: Session = Depends(deps.get_db), current_user: User = Depends(staff)):
    row = db.query(CalendarFeed).filter(CalendarFeed.user_id == current_user.id).first()
    return {"active": row is not None, "created_at": row.created_at if row else None}


@router.post("", response_model=CalendarFeedLinkOut, summary="Make a new calendar link (the old one stops working)")
def rotate_feed(db: Session = Depends(deps.get_db), current_user: User = Depends(staff)):
    token = secrets.token_urlsafe(32)
    row = db.query(CalendarFeed).filter(CalendarFeed.user_id == current_user.id).first()
    if row is None:
        row = CalendarFeed(user_id=current_user.id)
        db.add(row)
    row.token_digest, row.created_at = _digest(token), utcnow()
    db.commit()
    # shown once: only the digest is kept
    return {"url": _url(token)}


@router.delete("", response_model=CalendarFeedOut, summary="Turn my calendar link off")
def revoke_feed(db: Session = Depends(deps.get_db), current_user: User = Depends(staff)):
    db.query(CalendarFeed).filter(CalendarFeed.user_id == current_user.id).delete()
    db.commit()
    return {"active": False, "created_at": None}


def _text(value: str) -> str:
    # RFC 5545 TEXT: backslash, semicolon, comma and newlines are escaped
    escaped = (value or "").replace("\\", "\\\\")
    for char in (";", ","):
        escaped = escaped.replace(char, "\\" + char)
    return escaped.replace("\r\n", "\\n").replace("\n", "\\n")


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y%m%dT%H%M%SZ")


def _fold(line: str) -> str:
    # RFC 5545: lines over 75 octets continue on the next line after a space
    out, raw = [], line.encode()
    while len(raw) > 75:
        cut = 75
        while (raw[cut] & 0xC0) == 0x80:  # never split a UTF-8 character
            cut -= 1
        out.append(raw[:cut].decode())
        raw = b" " + raw[cut:]
    out.append(raw.decode())
    return "\r\n".join(out)


@public_router.get("/{token}.ics", summary="A specialist's visits as ICS (the link is the key)")
@limiter.limit(PUBLIC_BOOKING_READ_LIMIT)
def feed(token: str, request: Request, db: Session = Depends(deps.get_db), locale: str = Depends(deps.get_locale)):
    row = db.query(CalendarFeed).filter(CalendarFeed.token_digest == _digest(token)).first() if len(token) < 200 else None
    user = db.get(User, row.user_id) if row else None
    if row is None or user is None or user.deleted_at is not None:
        raise HTTPException(status_code=404, detail=_("not_allowed", locale))
    now = utcnow()
    visits = (db.query(Visit).filter(Visit.specialist_id == user.id, Visit.deleted_at.is_(None),
                                     Visit.status != "cancelled", Visit.date_start >= now - PAST,
                                     Visit.date_start <= now + AHEAD)
              .order_by(Visit.date_start, Visit.id).all())
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Xtrix//Visits//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{_text('Xtrix')}"]
    for visit in visits:
        end = visit.date_end or visit.date_start + timedelta(hours=1)
        lines += ["BEGIN:VEVENT", f"UID:visit-{visit.id}@xtrix", f"DTSTAMP:{_stamp(now)}",
                  f"DTSTART:{_stamp(visit.date_start)}", f"DTEND:{_stamp(end)}",
                  f"SUMMARY:{_text(visit.service_name or 'Xtrix')}",
                  f"STATUS:{'TENTATIVE' if visit.status == 'planned' else 'CONFIRMED'}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    body = "\r\n".join(_fold(line) for line in lines) + "\r\n"
    return Response(content=body, media_type="text/calendar; charset=utf-8",
                    headers={"Cache-Control": "private, max-age=300"})
