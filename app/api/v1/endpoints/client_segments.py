"""Client segments (D3).

Ready-made ones: counts here, the list and the exports filter by `segment`. Saved ones: a named set of the list's
filters, shared in the salon - the owner saves, renames and deletes them (owner-level, like the salon's client
fields), everyone reads them counted over the clients they can see.
"""
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import client_segments as segments_core
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.notification_access import notification_business_id
from app.api.core.permissions import (can_view_financials, get_accessible_client_ids, get_user_business_id,
                                      require_business_id)
from app.db.models.client_field import ClientField
from app.db.models.client_segment import ClientSegment
from app.db.models.user import User
from app.schemas.client_segment import ClientSegmentCountOut, ClientSegmentIn, ClientSegmentOut

router = APIRouter()


@router.get("/builtin", response_model=list[ClientSegmentCountOut])
def builtin_counts(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    business_id = get_user_business_id(current_user, db)
    members = segments_core.members_by_segment(db, business_id, None if business_id else current_user.id,
                                               with_debts=can_view_financials(current_user, db))
    visible = segments_core.narrowed(members, get_accessible_client_ids(db, current_user) or set())
    return [ClientSegmentCountOut(key=key, clients=len(visible[key])) for key in segments_core.SEGMENTS]


def _out(db: Session, user: User, segment: ClientSegment, locale: str) -> ClientSegmentOut:
    from app.api.v1.endpoints.clients import count_clients
    return ClientSegmentOut(id=segment.id, name=segment.name, filters=segment.filters or {},
                            clients=count_clients(db, user, segment.filters or {}, locale),
                            created_at=segment.created_at, updated_at=segment.updated_at)


def _own(db: Session, business_id: int, segment_id: int, locale: str) -> ClientSegment:
    segment = db.query(ClientSegment).filter(ClientSegment.id == segment_id,
                                             ClientSegment.business_id == business_id).first()
    if segment is None:
        raise HTTPException(status_code=404, detail=_("client_segment_not_found", locale))
    return segment


def _checked(db: Session, business_id: int, payload: ClientSegmentIn, locale: str,
             segment_id: int | None = None) -> dict:
    filters = payload.filters.model_dump(exclude_none=True)
    if "field_id" in filters and db.query(ClientField).filter(
            ClientField.id == filters["field_id"], ClientField.business_id == business_id,
            ClientField.archived_at.is_(None)).first() is None:
        raise HTTPException(status_code=404, detail=_("client_field_not_found", locale))
    taken = db.query(ClientSegment).filter(ClientSegment.business_id == business_id,
                                           ClientSegment.name_key == payload.name.casefold())
    if segment_id is not None:
        taken = taken.filter(ClientSegment.id != segment_id)
    if taken.first() is not None:
        raise HTTPException(status_code=409, detail=_("client_segment_name_taken", locale))
    return filters


@router.get("", response_model=list[ClientSegmentOut])
def list_segments(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    rows = db.query(ClientSegment).filter(ClientSegment.business_id == business_id).order_by(
        ClientSegment.name_key, ClientSegment.id).all()
    return [_out(db, current_user, row, locale) for row in rows]


@router.post("", response_model=ClientSegmentOut, status_code=201)
def create_segment(
    payload: ClientSegmentIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = notification_business_id(db, current_user, locale)
    filters = _checked(db, business_id, payload, locale)
    segment = ClientSegment(business_id=business_id, name=payload.name, name_key=payload.name.casefold(),
                            filters=filters)
    db.add(segment)
    db.commit()
    db.refresh(segment)
    return _out(db, current_user, segment, locale)


@router.put("/{segment_id}", response_model=ClientSegmentOut)
def update_segment(
    segment_id: int,
    payload: ClientSegmentIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = notification_business_id(db, current_user, locale)
    segment = _own(db, business_id, segment_id, locale)
    segment.filters = _checked(db, business_id, payload, locale, segment.id)
    segment.name, segment.name_key, segment.updated_at = payload.name, payload.name.casefold(), utcnow()
    db.commit()
    db.refresh(segment)
    return _out(db, current_user, segment, locale)


@router.delete("/{segment_id}", status_code=204)
def delete_segment(
    segment_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = notification_business_id(db, current_user, locale)
    db.delete(_own(db, business_id, segment_id, locale))
    db.commit()
    return Response(status_code=204)
