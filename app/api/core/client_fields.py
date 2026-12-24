"""Values of the salon's own client fields (D1.1): one check per field kind.

A `file` field (W94) stores {key, filename, content_type, size_bytes, uploaded_at} as its value; the key is made
by the server and never leaves it. Such a value comes only through the upload, not through the values form.
"""
import math
from datetime import date, datetime
from typing import Any

from app.db.models.client_field import ClientField

MAX_FIELDS = 50
MAX_TEXT = 1000
MAX_NUMBER = 1e12
LIST_KINDS = ("select", "multiselect")
FILE_KIND = "file"


class FieldValueError(Exception):
    """`code` is an i18n key."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, list) and not value)


def clean_value(field: ClientField, value: Any) -> Any:
    """The value to store, or FieldValueError. Empty values are the caller's business."""
    kind = field.kind
    if kind == "text":
        if not isinstance(value, str) or len(value.strip()) > MAX_TEXT:
            raise FieldValueError("client_field_value_invalid")
        return value.strip()
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or abs(value) > MAX_NUMBER:
            raise FieldValueError("client_field_value_invalid")
        return value
    if kind == "checkbox":
        if not isinstance(value, bool):
            raise FieldValueError("client_field_value_invalid")
        return value
    options = field.options or []
    if kind == "select":
        if value not in options:
            raise FieldValueError("client_field_value_invalid")
        return value
    if kind == "multiselect":
        if not isinstance(value, list) or any(item not in options for item in value):
            raise FieldValueError("client_field_value_invalid")
        return list(dict.fromkeys(value))
    if kind in ("date", "datetime"):
        if not isinstance(value, str):
            raise FieldValueError("client_field_value_invalid")
        try:
            parsed = date.fromisoformat(value) if kind == "date" else datetime.fromisoformat(value)
        except ValueError as exc:
            raise FieldValueError("client_field_value_invalid") from exc
        if not 1900 <= parsed.year <= 2100:
            raise FieldValueError("client_field_value_invalid")
        return parsed.isoformat()
    # a file comes through the upload only (FILE_KIND), and an unknown kind takes nothing
    raise FieldValueError("client_field_value_invalid")


def file_key(stored: Any) -> str | None:
    """The storage key of a stored file value, if it is one."""
    if isinstance(stored, dict) and isinstance(stored.get("key"), str) and stored["key"]:
        return stored["key"]
    return None


def public_value(field: ClientField, stored: Any, client_id: int) -> Any:
    """What the card gets: a file without its storage key, with the download address."""
    if field.kind != FILE_KIND or not isinstance(stored, dict):
        return stored
    return {
        "filename": stored.get("filename"), "content_type": stored.get("content_type"),
        "size_bytes": stored.get("size_bytes"), "uploaded_at": stored.get("uploaded_at"),
        "url": f"/clients/{client_id}/fields/{field.id}/file",
    }


def matches(field: ClientField, stored: Any, wanted: str | None) -> bool:
    """Whether a stored value passes the list filter; no wanted value means "filled in"."""
    if wanted is None or not wanted.strip():
        return not is_empty(stored)
    wanted = wanted.strip().casefold()
    if field.kind == "text":
        return isinstance(stored, str) and wanted in stored.casefold()
    if field.kind == "multiselect":
        return isinstance(stored, list) and any(str(item).casefold() == wanted for item in stored)
    if field.kind == "checkbox":
        return isinstance(stored, bool) and ("true" if stored else "false") == wanted
    if field.kind == FILE_KIND:
        return isinstance(stored, dict) and wanted in str(stored.get("filename") or "").casefold()
    return str(stored).casefold() == wanted


def export_text(stored: Any) -> str:
    if stored is None:
        return ""
    if isinstance(stored, bool):
        return "yes" if stored else "no"
    if isinstance(stored, list):
        return ", ".join(str(item) for item in stored)
    if isinstance(stored, dict):
        # a file: its name, never the storage key
        return str(stored.get("filename") or "")
    return str(stored)


def booking_fields(db, business_id: int) -> list[ClientField]:
    """Active fields the public booking form asks, in the owner's order."""
    return (db.query(ClientField)
            .filter(ClientField.business_id == business_id, ClientField.archived_at.is_(None),
                    ClientField.in_booking.is_(True), ClientField.kind != FILE_KIND)
            .order_by(ClientField.position, ClientField.id).all())


def check_booking_answers(fields: list[ClientField], answers: dict[str, Any] | None) -> dict[int, Any]:
    """A guest's answers, checked like the card. Only booking fields; required ones must be there."""
    answers = answers or {}
    by_id = {str(field.id): field for field in fields}
    if any(key not in by_id for key in answers):
        raise FieldValueError("client_field_not_found")
    cleaned: dict[int, Any] = {}
    for key, field in by_id.items():
        value = answers.get(key)
        if is_empty(value):
            if field.required:
                raise FieldValueError("client_field_required")
            continue
        cleaned[field.id] = clean_value(field, value)
    return cleaned


def fill_empty(db, client_id: int, cleaned: dict[int, Any]) -> None:
    """A guest may fill what the card lacks; what the salon already has stays (anyone can type a phone)."""
    from app.db.models.client_field import ClientFieldValue

    if not cleaned:
        return
    have = {row.field_id for row in db.query(ClientFieldValue.field_id).filter(
        ClientFieldValue.client_id == client_id, ClientFieldValue.field_id.in_(list(cleaned)))}
    for field_id, value in cleaned.items():
        if field_id not in have:
            db.add(ClientFieldValue(field_id=field_id, client_id=client_id, value=value))


def hidden_field_ids(db, user, business_id: int) -> set[int]:
    """Fields of the salon this user may not see (D1.4): limited to roles they do not have.

    Owners, co-owners and solo masters see every field; so does staff when a field has no roles.
    Staff without a role see only the fields open to everyone.
    """
    from app.api.core.permissions import get_staff_record
    staff = get_staff_record(db, user)
    if staff is None:
        return set()
    ref = staff.role_ref or None
    rows = db.query(ClientField.id, ClientField.visible_roles).filter(ClientField.business_id == business_id)
    return {field_id for field_id, roles in rows if roles and ref not in roles}


def clean_roles(db, business_id: int, refs: list[str]) -> list[str] | None:
    """The refs without repeats, or None when one names no ready role and no live role of this salon."""
    from app.api.core import roles
    cleaned: list[str] = []
    for ref in refs:
        if roles.resolve(db, ref, business_id) is None:
            return None
        if ref not in cleaned:
            cleaned.append(ref)
    return cleaned
