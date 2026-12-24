"""H3: connect a master's Google Calendar; visits go there one way (see app/api/core/google_calendar.py)."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import google_calendar
from app.api.core.i18n import _
from app.api.core.logger import logger
from app.db.models.google_calendar import GoogleCalendarLink
from app.db.models.user import User
from app.schemas.datetimes import UtcDatetime

router = APIRouter()
staff = deps.role_required("admin", "business_owner", "specialist", "employee")


class GoogleCalendarStateOut(BaseModel):
    available: bool
    connected: bool
    # active | revoked (Google refused the grant: connect again)
    status: Optional[str] = None
    last_error: Optional[str] = None
    connected_at: Optional[UtcDatetime] = None


class GoogleCalendarConnectOut(BaseModel):
    url: str


class GoogleCalendarCallbackIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=2048)
    state: str = Field(..., min_length=1, max_length=200)


def _state(db: Session, user: User) -> dict:
    link = db.query(GoogleCalendarLink).filter(GoogleCalendarLink.user_id == user.id).first()
    return {"available": google_calendar.available(), "connected": link is not None,
            "status": link.status if link else None, "last_error": link.last_error if link else None,
            "connected_at": link.created_at if link else None}


def _require_available(locale: str) -> None:
    if not google_calendar.available():
        raise HTTPException(status_code=503, detail=_("google_calendar_unavailable", locale))


@router.get("", response_model=GoogleCalendarStateOut, summary="Is my Google Calendar connected")
def my_google_calendar(db: Session = Depends(deps.get_db), current_user: User = Depends(staff)):
    return _state(db, current_user)


@router.post("/connect", response_model=GoogleCalendarConnectOut,
             summary="Start connecting Google Calendar: the Google consent page to open")
def start_connect(current_user: User = Depends(staff), locale: str = Depends(deps.get_locale)):
    _require_available(locale)
    return {"url": google_calendar.authorization_url(current_user.id)}


@router.post("/callback", response_model=GoogleCalendarStateOut,
             summary="Finish connecting: the code and state Google sent back to the web page")
def finish_connect(body: GoogleCalendarCallbackIn, db: Session = Depends(deps.get_db),
                   current_user: User = Depends(staff), locale: str = Depends(deps.get_locale)):
    _require_available(locale)
    if not google_calendar.state_is_valid(body.state, current_user.id):
        raise HTTPException(status_code=400, detail=_("google_calendar_state_invalid", locale))
    try:
        google_calendar.connect(db, current_user.id, body.code)
    except Exception as exc:
        db.rollback()
        logger.info(f"Google Calendar connect failed for user {current_user.id}: {type(exc).__name__}")
        raise HTTPException(status_code=502, detail=_("google_calendar_connect_failed", locale))
    return _state(db, current_user)


@router.delete("", response_model=GoogleCalendarStateOut, summary="Disconnect my Google Calendar")
def disconnect(db: Session = Depends(deps.get_db), current_user: User = Depends(staff)):
    google_calendar.disconnect(db, current_user.id)
    return _state(db, current_user)
