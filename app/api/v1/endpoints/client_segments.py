"""Client segments (D3): counts of the ready-made segments; the list and the exports filter by `segment`."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import client_segments as segments_core
from app.api.core.permissions import get_accessible_client_ids, get_user_business_id
from app.db.models.user import User
from app.schemas.client_segment import ClientSegmentCountOut

router = APIRouter()


@router.get("/builtin", response_model=list[ClientSegmentCountOut])
def builtin_counts(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    business_id = get_user_business_id(current_user, db)
    members = segments_core.members_by_segment(db, business_id, None if business_id else current_user.id)
    visible = segments_core.narrowed(members, get_accessible_client_ids(db, current_user) or set())
    return [ClientSegmentCountOut(key=key, clients=len(visible[key])) for key in segments_core.SEGMENTS]
