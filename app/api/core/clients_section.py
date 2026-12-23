"""Salon-wide client lists a staff role may keep: tags and saved segments (W64).

The owner (or a solo specialist) keeps them as before. A staff member does through a role - not the old
checkboxes - whose "clients" section is at edit. `whole_salon`: the change rewrites every client card of the
salon, so a staff member limited to assigned clients stays out.
"""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.api.core import roles
from app.api.core.i18n import _
from app.api.core.notification_access import notification_business_id
from app.api.core.permissions import _staff_permissions, get_staff_record, staff_business_id
from app.db.models.user import User


def clients_edit_business_id(db: Session, user: User, locale: str, whole_salon: bool = False) -> int:
    staff = get_staff_record(db, user)
    if staff is None:
        return notification_business_id(db, user, locale)
    business_id = staff_business_id(db, staff)
    role = roles.resolve(db, staff.role_ref, business_id) if getattr(staff, "role_ref", None) else None
    if (role is None or not business_id
            or not roles.allows(roles.normalize(dict(role.sections or {})), "clients", "edit")
            or (whole_salon and _staff_permissions(staff).assigned_client_ids)):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return business_id
