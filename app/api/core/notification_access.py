"""Owner-level access to a business's notification settings and delivery log.

Notifications are configured for the whole business, so staff can't read or change them
even when they are allowed to manage clients and visits - unless their role opens the section (W50).
"""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.api.core.i18n import _
from app.api.core.permissions import get_staff_record, get_user_business_id, staff_business_id
from app.db.models.user import User


def notification_business_id(db: Session, user: User, locale: str) -> int:
    allowed = user.role == "admin" or (
        user.role in ("business_owner", "specialist") and not get_staff_record(db, user)
    )
    if not allowed:
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    business_id = get_user_business_id(user, db)
    if not business_id:
        raise HTTPException(status_code=404, detail=_("business_not_found", locale))
    return business_id


def section_business_id(db: Session, user: User, locale: str, section: str, level: str) -> int:
    """Owner-level as above, or a staff member whose role opens `section` at `level` (I1, W50).

    Campaigns, message templates and the delivery log follow "campaigns", the notification settings
    follow "settings". Staff without a role keep the old rule: these screens are the owner's."""
    staff = get_staff_record(db, user)
    if staff is not None and getattr(staff, "role_ref", None):
        from app.api.core import roles
        business_id = staff_business_id(db, staff)
        role = roles.resolve(db, staff.role_ref, business_id)
        if role is not None and business_id and roles.allows(roles.normalize(dict(role.sections or {})), section, level):
            return business_id
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return notification_business_id(db, user, locale)
