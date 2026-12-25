"""XT-1208: «Write to us» in the CRM help panel.

A short message and, if the user wants, a contact go by e-mail to the support address (SUPPORT_EMAIL) with the app
version, the screen and the language, so support sees where it happened. Nothing about the salon's clients is
attached; the user's own text is all there is. Without a support address the form is off. The e-mail leaves only
through the installation's own transport (and its staging allow-list / capture), never anywhere else.
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.config import settings
from app.api.core.notification_transport import OutboundMessage, get_notification_transport
from app.api.core.permissions import get_user_business_id
from app.api.middleware.rate_limit import limiter, user_or_ip
from app.db.models.user import User

router = APIRouter()
STAFF = ("admin", "business_owner", "specialist", "employee")
SUPPORT_MESSAGE_LIMIT = "5/minute"


class SupportConfigOut(BaseModel):
    enabled: bool = Field(description="Whether the help panel offers «Write to us»")


class SupportMessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    contact: Optional[str] = Field(None, max_length=200, description="How to answer, if not the account e-mail")
    screen: Optional[str] = Field(None, max_length=200, description="The CRM path the panel was opened on")
    app_version: Optional[str] = Field(None, max_length=64)
    language: Optional[str] = Field(None, max_length=16)

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("message must not be empty")
        return value

    @field_validator("contact", "screen", "app_version", "language")
    @classmethod
    def _trimmed(cls, value: Optional[str]) -> Optional[str]:
        return (value or "").strip() or None


class SupportMessageOut(BaseModel):
    status: Literal["sent", "captured"]


def _address() -> str:
    return (settings.support_email or "").strip()


@router.get("/config", response_model=SupportConfigOut, summary="Whether «Write to us» is available")
def support_config(current_user: User = Depends(deps.role_required(*STAFF))) -> SupportConfigOut:
    return SupportConfigOut(enabled=bool(_address()))


@router.post("/messages", response_model=SupportMessageOut, status_code=status.HTTP_202_ACCEPTED,
             summary="Send a message from the help panel to support")
@limiter.limit(SUPPORT_MESSAGE_LIMIT, key_func=user_or_ip)
def send_support_message(
    request: Request,
    payload: SupportMessageIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF)),
) -> SupportMessageOut:
    address = _address()
    if not address:
        raise HTTPException(404, detail={"code": "support_unavailable", "message": "Support messages are not available."})
    lines = [
        payload.message,
        "",
        "---",
        f"Contact: {payload.contact or '-'}",
        f"Account: user {current_user.id}, {current_user.email or current_user.phone or '-'}, role {current_user.role}",
        f"Business: {get_user_business_id(current_user, db) or '-'}",
        f"Screen: {payload.screen or '-'}",
        f"App version: {payload.app_version or '-'}",
        f"Language: {payload.language or '-'}",
    ]
    result = get_notification_transport().send(OutboundMessage(
        channel="email", recipient=address, subject=f"Xtrix help panel: message from user {current_user.id}",
        text="\n".join(lines)))
    if result.status not in ("sent", "captured"):
        raise HTTPException(503, detail={"code": "support_send_failed", "message": "The message could not be sent."})
    return SupportMessageOut(status=result.status)
