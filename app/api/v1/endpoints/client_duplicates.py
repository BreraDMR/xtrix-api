"""Duplicate clients (D5): find them and preview a merge. Owner-level - a merge rewrites the salon's records."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import client_merge
from app.api.core.i18n import _
from app.api.core.notification_access import notification_business_id
from app.db.models.client import Client
from app.db.models.user import User
from app.schemas.client_merge import DuplicateGroupOut, MergePreviewOut

router = APIRouter()


def salon_client(db: Session, business_id: int, client_id: int, locale: str) -> Client:
    client = next((c for c in client_merge.salon_clients(db, business_id) if c.id == client_id), None)
    if client is None:
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    return client


@router.get("", response_model=list[DuplicateGroupOut])
def list_duplicates(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    return client_merge.find_duplicates(db, notification_business_id(db, current_user, locale))


@router.get("/preview", response_model=MergePreviewOut)
def preview_merge(
    keep: int = Query(..., ge=1, description="The card that stays"),
    merge: int = Query(..., ge=1, description="The duplicate merged into it"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = notification_business_id(db, current_user, locale)
    if keep == merge:
        raise HTTPException(status_code=422, detail=_("client_merge_same", locale))
    return client_merge.preview(db, business_id, salon_client(db, business_id, keep, locale),
                                salon_client(db, business_id, merge, locale))
