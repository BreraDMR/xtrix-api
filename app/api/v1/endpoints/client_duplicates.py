"""Duplicate clients (D5): find them and preview a merge. Owner-level - a merge rewrites the salon's records -
or a staff member whose role gives "clients: edit" over all the salon's clients (W63)."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import client_merge, roles
from app.api.core.i18n import _
from app.api.core.notification_access import notification_business_id
from app.api.core.permissions import _staff_permissions, get_staff_record, staff_business_id
from app.api.core.section_access import contacts_hidden
from app.db.models.client import Client
from app.db.models.user import User
from app.db.models.client_merge import ClientMerge
from app.schemas.client_merge import (
    ClientMergeIn,
    ClientMergeOut,
    DuplicateClientOut,
    DuplicateGroupOut,
    MergePreviewOut,
)

router = APIRouter()


def _business_id(db: Session, user: User, locale: str) -> int:
    staff = get_staff_record(db, user)
    if staff is None:
        return notification_business_id(db, user, locale)
    # a merge touches every card of the salon: a staff member limited to assigned clients stays out
    business_id = staff_business_id(db, staff)
    role = roles.resolve(db, staff.role_ref, business_id) if getattr(staff, "role_ref", None) else None
    if (role is None or not business_id or _staff_permissions(staff).assigned_client_ids
            or not roles.allows(roles.normalize(dict(role.sections or {})), "clients", "edit")):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return business_id


_NO_CONTACTS = {"contact_phone": None, "contact_email": None}  # a role that hides them (I1)


def _card(client) -> DuplicateClientOut:
    return DuplicateClientOut.model_validate(client).model_copy(update=_NO_CONTACTS)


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
    groups = client_merge.find_duplicates(db, _business_id(db, current_user, locale))
    if contacts_hidden(db, current_user):
        groups = [{**group, "clients": [_card(card) for card in group["clients"]]} for group in groups]
    return groups


@router.get("/preview", response_model=MergePreviewOut)
def preview_merge(
    keep: int = Query(..., ge=1, description="The card that stays"),
    merge: int = Query(..., ge=1, description="The duplicate merged into it"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = _business_id(db, current_user, locale)
    if keep == merge:
        raise HTTPException(status_code=422, detail=_("client_merge_same", locale))
    out = client_merge.preview(db, business_id, salon_client(db, business_id, keep, locale),
                               salon_client(db, business_id, merge, locale))
    if contacts_hidden(db, current_user):
        out = {**out, "keep": _card(out["keep"]), "merge": _card(out["merge"]), "contacts_to_add": []}
    return out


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
    business_id = _business_id(db, current_user, locale)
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
    business_id = _business_id(db, current_user, locale)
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
    business_id = _business_id(db, current_user, locale)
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
