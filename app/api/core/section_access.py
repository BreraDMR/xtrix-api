"""Section gates of roles (I1): a staff member's role may close a section; nobody else is touched.

Staff without a role keep working as before - the gates only narrow what a role leaves closed.
"""
from typing import Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import roles
from app.api.core.i18n import _
from app.api.core.permissions import get_staff_record, staff_business_id
from app.db.models.user import User


def staff_allows(db: Session, user: User, section: str, level: str) -> bool:
    staff = get_staff_record(db, user)
    if staff is None:
        return True
    role = roles.resolve(db, getattr(staff, "role_ref", None), staff_business_id(db, staff))
    if role is None:
        return True
    return roles.allows(roles.normalize(dict(role.sections or {})), section, level)


def require_section(section: str, level: str = "view", write_level: Optional[str] = None):
    """A dependency: the section at `level` for reads, at `write_level` (if given) for other methods."""
    def gate(request: Request, db: Session = Depends(deps.get_db),
             current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
        needed = level
        if write_level and request.method not in ("GET", "HEAD", "OPTIONS"):
            needed = write_level
        if not staff_allows(db, current_user, section, needed):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return gate
