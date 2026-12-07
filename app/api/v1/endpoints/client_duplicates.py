"""Duplicate clients (D5): find them and preview a merge. Owner-level - a merge rewrites the salon's records."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import client_merge
from app.api.core.i18n import _
from app.api.core.notification_access import notification_business_id
from app.db.models.client import Client
from app.db.models.user import User
from app.db.models.client_merge import ClientMerge
from app.schemas.client_merge import ClientMergeIn, ClientMergeOut, DuplicateGroupOut, MergePreviewOut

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


def _merge_out(record: ClientMerge) -> ClientMergeOut:
    journal = record.journal or {}
    areas = {table: area for area, table, _condition in client_merge.MOVES}
    moved = [{"area": areas.get(table, table), "count": len(ids)} for table, ids in journal.get("moved", {}).items() if ids]
    if journal.get("cashback"):
        moved.append({"area": "cashback", "count": len(journal["cashback"])})
    return ClientMergeOut(id=record.id, keep_id=record.keep_id, merge_id=record.merge_id, moved=moved,
                          left=[{"area": area, "count": count} for area, count in journal.get("left", {}).items()],
                          created_at=record.created_at, undone_at=record.undone_at)


@router.post("/merge", response_model=ClientMergeOut)
def merge_clients(
    payload: ClientMergeIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """Move this salon's records of the duplicate to the kept card and take the duplicate out of the salon."""
    business_id = notification_business_id(db, current_user, locale)
    if payload.keep == payload.merge:
        raise HTTPException(status_code=422, detail=_("client_merge_same", locale))
    keep = salon_client(db, business_id, payload.keep, locale)
    dup = salon_client(db, business_id, payload.merge, locale)
    record = client_merge.merge(db, business_id, keep, dup, current_user.id)
    db.commit()
    db.refresh(record)
    return _merge_out(record)


@router.get("/merges", response_model=list[ClientMergeOut])
def list_merges(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = notification_business_id(db, current_user, locale)
    rows = (db.query(ClientMerge).filter(ClientMerge.business_id == business_id)
            .order_by(ClientMerge.created_at.desc(), ClientMerge.id.desc()).limit(100).all())
    return [_merge_out(row) for row in rows]


@router.post("/merges/{merge_record_id}/undo", response_model=ClientMergeOut)
def undo_merge(
    merge_record_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = notification_business_id(db, current_user, locale)
    record = (db.query(ClientMerge).filter(ClientMerge.id == merge_record_id, ClientMerge.business_id == business_id)
              .with_for_update().first())
    if record is None:
        raise HTTPException(status_code=404, detail=_("client_merge_not_found", locale))
    if record.undone_at is not None:
        raise HTTPException(status_code=409, detail=_("client_merge_undone", locale))
    keep = db.get(Client, record.keep_id) if record.keep_id else None
    dup = db.get(Client, record.merge_id) if record.merge_id else None
    if keep is None or dup is None:
        raise HTTPException(status_code=409, detail=_("client_merge_card_gone", locale))
    client_merge.undo(db, record, keep, dup, current_user.id)
    db.commit()
    db.refresh(record)
    return _merge_out(record)
