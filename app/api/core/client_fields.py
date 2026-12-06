"""Values of the salon's own client fields (D1.1): one check per field kind."""
import math
from datetime import date, datetime
from typing import Any

from app.db.models.client_field import ClientField

MAX_FIELDS = 50
MAX_TEXT = 1000
MAX_NUMBER = 1e12
LIST_KINDS = ("select", "multiselect")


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
    raise FieldValueError("client_field_value_invalid")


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
    return str(stored).casefold() == wanted


def export_text(stored: Any) -> str:
    if stored is None:
        return ""
    if isinstance(stored, bool):
        return "yes" if stored else "no"
    if isinstance(stored, list):
        return ", ".join(str(item) for item in stored)
    return str(stored)
