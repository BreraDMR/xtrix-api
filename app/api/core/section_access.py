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
    if staff is None or not getattr(staff, "role_ref", None):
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


def contacts_hidden(db: Session, user: User) -> bool:
    """The staff member's role hides the clients' phone and e-mail (I1)."""
    staff = get_staff_record(db, user)
    if staff is None or not getattr(staff, "role_ref", None):
        return False
    role = roles.resolve(db, getattr(staff, "role_ref", None), staff_business_id(db, staff))
    if role is None:
        return False
    return bool(role.hide_contacts) or not roles.allows(roles.normalize(dict(role.sections or {})), "contacts", "view")


_CONTACT_KEYS = {"contact_phone": None, "contact_email": None, "contacts": []}


def strip_contacts(value):
    """A client answer (model, dict, page or list of them) without phone and e-mail."""
    from pydantic import BaseModel
    if isinstance(value, BaseModel):
        value = value.model_dump()
    if isinstance(value, list):
        return [strip_contacts(item) for item in value]
    if isinstance(value, dict):
        out = dict(value)
        for key, empty in _CONTACT_KEYS.items():
            if key in out:
                out[key] = list(empty) if isinstance(empty, list) else empty
        if isinstance(out.get("items"), list):
            out["items"] = strip_contacts(out["items"])
        return out
    # an ORM client: through its answer schema first
    from app.schemas.client import ClientOut
    return strip_contacts(ClientOut.model_validate(value))


def hides_contacts(endpoint):
    """Endpoint decorator: the answer goes without client contacts when the caller's role hides them."""
    import functools

    @functools.wraps(endpoint)
    def wrapper(*args, **kwargs):
        result = endpoint(*args, **kwargs)
        db, user = kwargs.get("db"), kwargs.get("current_user")
        if db is not None and user is not None and contacts_hidden(db, user):
            return strip_contacts(result)
        return result
    return wrapper


def owner_or_section(section: str, level: str, *also: tuple[str, str]):
    """A dependency for owner screens a role may open (W57): admins and owners as before; a staff member only when
    their role gives `section` at `level` (and every `also` section at its level). Staff without a role keep the
    old rule - 403."""
    def gate(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
             locale: str = Depends(deps.get_locale)) -> User:
        if current_user.role in ("admin", "business_owner"):
            return current_user
        staff = get_staff_record(db, current_user)
        role = roles.resolve(db, staff.role_ref, staff_business_id(db, staff)) if staff is not None and getattr(
            staff, "role_ref", None) else None
        sections = roles.normalize(dict(role.sections or {})) if role is not None else {}
        if role is None or not all(roles.allows(sections, name, at) for name, at in ((section, level), *also)):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
        return current_user
    return gate
