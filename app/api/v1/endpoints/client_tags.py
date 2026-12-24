"""The salon's client tags (D2): list with counts, colours, bulk tagging, rename and remove.

Everyone in the salon reads the list (counted over the clients they see). Tagging many clients needs the right to
edit clients and only clients the user sees - any other id is 404 and nothing changes. Colours, rename and remove
change the whole salon, so they are owner-level like the salon's client fields - or a staff role's with "clients: edit"
(W64; rename and remove not for staff limited to assigned clients).
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import client_tags as tags_core
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.clients_section import clients_edit_business_id
from app.api.core.permissions import can_edit_clients, get_accessible_client_ids, require_business_id
from app.db.models.business import Business
from app.db.models.client_tag import ClientTagColor
from app.db.models.user import User
from app.schemas.client_profile import MAX_TAGS
from app.schemas.client_tag import (
    ClientTagApplyIn, ClientTagChangedOut, ClientTagColorIn, ClientTagOut, ClientTagRemoveIn, ClientTagRenameIn,
)

router = APIRouter()


def _visible(db: Session, user: User) -> set[int]:
    return get_accessible_client_ids(db, user) or set()


def _one(db: Session, business_id: int, name: str, visible: set[int] | None = None) -> ClientTagOut:
    key = name.casefold()
    for item in tags_core.summary(db, business_id, visible):
        if item["name"].casefold() == key:
            return ClientTagOut(**item)
    return ClientTagOut(name=name, color=None, clients=0)


@router.get("", response_model=list[ClientTagOut])
def list_tags(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    return tags_core.summary(db, business_id, _visible(db, current_user))


@router.put("", response_model=ClientTagOut)
def set_color(
    payload: ClientTagColorIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = clients_edit_business_id(db, current_user, locale)
    key = payload.name.casefold()
    row = tags_core.colors(db, business_id).get(key)
    if payload.color is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(ClientTagColor(business_id=business_id, name=payload.name, name_key=key, color=payload.color))
    else:
        row.color = payload.color
        row.updated_at = utcnow()
    db.commit()
    return _one(db, business_id, payload.name, _visible(db, current_user))


@router.post("/apply", response_model=ClientTagChangedOut)
def apply_tags(
    payload: ClientTagApplyIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    if not can_edit_clients(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if not payload.add and not payload.remove:
        raise HTTPException(status_code=422, detail=_("client_tags_nothing_to_do", locale))
    if payload.client_ids is not None:
        wanted = set(payload.client_ids)
        if not wanted <= _visible(db, current_user):
            raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    else:
        # everyone in the segment that this user sees (D4)
        from app.api.core.client_filters import matching_client_ids
        wanted = matching_client_ids(db, business_id, payload.filters.model_dump(exclude_none=True),
                                     within=_visible(db, current_user))
        if not wanted:
            return ClientTagChangedOut(changed=0)
    rows = {row.client_id: row for row in tags_core.relations(db, business_id, wanted)}
    if set(rows) != wanted:
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    planned = {}
    for client_id, row in rows.items():
        before = tags_core.card_tags(row)
        after = tags_core.edited(before, payload.add, payload.remove)
        if len(after) > MAX_TAGS:
            raise HTTPException(status_code=422, detail=_("client_tags_too_many", locale))
        if after != before:
            planned[client_id] = after
    for client_id, after in planned.items():
        rows[client_id].tags = after
    db.commit()
    return ClientTagChangedOut(changed=len(planned))


def _rewrite(db: Session, business_id: int, change) -> int:
    changed = 0
    for row in tags_core.relations(db, business_id):
        before = tags_core.card_tags(row)
        after = change(before)
        if after != before:
            row.tags = after
            changed += 1
    return changed


@router.post("/rename", response_model=ClientTagChangedOut)
def rename_tag(
    payload: ClientTagRenameIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = clients_edit_business_id(db, current_user, locale, whole_salon=True)
    old, new = payload.name.casefold(), payload.new_name.casefold()

    def change(tags: list[str]) -> list[str]:
        if not any(tag.casefold() == old for tag in tags):
            return tags
        if old == new:
            return [payload.new_name if tag.casefold() == old else tag for tag in tags]
        if any(tag.casefold() == new for tag in tags):
            return [tag for tag in tags if tag.casefold() != old]
        return [payload.new_name if tag.casefold() == old else tag for tag in tags]

    changed = _rewrite(db, business_id, change)
    business = db.get(Business, business_id)
    if business is not None and (business.noshow_rule_tag or "").casefold() == old:
        # the no-show rule keeps tagging with the new name
        business.noshow_rule_tag = payload.new_name
    coloured = tags_core.colors(db, business_id)
    if old in coloured:
        row = coloured[old]
        if old != new and new in coloured:
            db.delete(row)  # the tag it merges into keeps its own colour
        else:
            row.name, row.name_key, row.updated_at = payload.new_name, new, utcnow()
    db.commit()
    return ClientTagChangedOut(changed=changed)


@router.post("/remove", response_model=ClientTagChangedOut)
def remove_tag(
    payload: ClientTagRemoveIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = clients_edit_business_id(db, current_user, locale, whole_salon=True)
    key = payload.name.casefold()
    changed = _rewrite(db, business_id, lambda tags: [tag for tag in tags if tag.casefold() != key])
    row = tags_core.colors(db, business_id).get(key)
    if row is not None:
        db.delete(row)
    db.commit()
    return ClientTagChangedOut(changed=changed)
