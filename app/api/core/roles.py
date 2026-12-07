"""Roles and permissions by section (I1, PLAN 3.6).

Each section has a level: none, view or edit. Ready roles live here; a salon makes its own (salon_roles).
A staff member has a ready role, a salon role (`custom:<id>`) or none - with none the four old flags of
the staff row decide, exactly as before. The old checks read the role when there is one.
"""
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy.orm import Session

SECTIONS = ("visits", "clients", "contacts", "money", "payroll", "reports", "export", "campaigns", "settings",
            "stock")
LEVELS = ("none", "view", "edit")
_RANK = {level: rank for rank, level in enumerate(LEVELS)}


def _all(level: str, **overrides: str) -> dict[str, str]:
    return {section: overrides.get(section, level) for section in SECTIONS}


@dataclass(frozen=True)
class ReadyRole:
    ref: str
    sections: dict = field(default_factory=dict)
    hide_contacts: bool = False
    hide_amounts: bool = False


READY: dict[str, ReadyRole] = {role.ref: role for role in (
    ReadyRole("admin", _all("edit", payroll="none", reports="view")),
    ReadyRole("master", _all("none", visits="edit", clients="edit", contacts="view", stock="view")),
    ReadyRole("accountant", _all("none", visits="view", clients="view", money="edit", payroll="edit",
                                 reports="view", export="edit", stock="view")),
    ReadyRole("readonly", _all("view", payroll="none", export="none")),
)}

# what an old flag means in sections, both ways
FLAG_SECTIONS = {
    "can_create_visits": ("visits", "edit"),
    "can_edit_clients": ("clients", "edit"),
    "can_view_financials": ("money", "view"),
    "can_manage_services": ("settings", "edit"),
}


def allows(sections: dict, section: str, level: str) -> bool:
    return _RANK.get(sections.get(section, "none"), 0) >= _RANK[level]


def normalize(sections: dict) -> dict[str, str]:
    """Every section, unknown names and levels refused (ValueError); a section left out is none."""
    for name, level in sections.items():
        if name not in SECTIONS:
            raise ValueError(f"unknown section {name}")
        if level not in LEVELS:
            raise ValueError(f"unknown level {level}")
    return {section: sections.get(section, "none") for section in SECTIONS}


@dataclass
class Effective:
    role: Optional[str]
    sections: dict
    hide_contacts: bool = False
    hide_amounts: bool = False


def resolve(db: Session, ref: Optional[str], business_id: Optional[int]):
    """The ready role or this salon's live role a reference names; None when it names nothing valid."""
    if not ref:
        return None
    if ref in READY:
        return READY[ref]
    if ref.startswith("custom:") and ref[7:].isdigit() and business_id:
        from app.db.models.salon_role import SalonRole
        return db.query(SalonRole).filter(SalonRole.id == int(ref[7:]), SalonRole.business_id == business_id,
                                          SalonRole.archived_at.is_(None)).first()
    return None


def staff_effective(db: Session, staff, business_id: Optional[int]) -> Effective:
    role = resolve(db, getattr(staff, "role_ref", None), business_id)
    if role is not None:
        return Effective(staff.role_ref, normalize(dict(role.sections or {})), bool(role.hide_contacts),
                         bool(role.hide_amounts))
    # no role: the old flags, spelled as sections (staff always saw visits, clients and their contacts)
    from app.schemas.employee import EmployeePermissions
    flags = EmployeePermissions(**(staff.permissions or {}))
    sections = _all("none", visits="edit" if flags.can_create_visits else "view",
                    clients="edit" if flags.can_edit_clients else "view", contacts="view",
                    money="view" if flags.can_view_financials else "none",
                    settings="edit" if flags.can_manage_services else "none")
    return Effective(None, sections)


def staff_flag(db: Session, staff, business_id: Optional[int], flag: str) -> Optional[bool]:
    """An old flag through the staff member's role; None when they have no role (the flag itself decides)."""
    role = resolve(db, getattr(staff, "role_ref", None), business_id)
    if role is None:
        return None
    if flag == "can_view_financials" and role.hide_amounts:
        # "hide amounts" hides money whatever the money section says
        return False
    section, level = FLAG_SECTIONS[flag]
    return allows(normalize(dict(role.sections or {})), section, level)
