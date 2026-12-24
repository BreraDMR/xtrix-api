"""Owner-level salon settings a staff role may keep through one of its sections (W65).

The owner (or a solo specialist) keeps them as before. A staff member does through a role - not the old
checkboxes - whose `section` is at `level`; staff without a role keep the old rule (403).
"""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.api.core import roles
from app.api.core.i18n import _
from app.api.core.notification_access import notification_business_id
from app.api.core.permissions import get_staff_record, staff_business_id
from app.db.models.user import User


def role_section_business_id(db: Session, user: User, locale: str, section: str, level: str = "edit") -> int:
    staff = get_staff_record(db, user)
    if staff is None:
        return notification_business_id(db, user, locale)
    business_id = staff_business_id(db, staff)
    role = roles.resolve(db, staff.role_ref, business_id) if getattr(staff, "role_ref", None) else None
    if role is None or not business_id or not roles.allows(roles.normalize(dict(role.sections or {})), section, level):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return business_id
