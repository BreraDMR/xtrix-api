from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.base import InputModel

ClientFieldKind = Literal["text", "number", "select", "multiselect", "date", "datetime", "checkbox", "file"]
MAX_OPTIONS = 50


def _label(value: Optional[str]) -> Optional[str]:
    if value is None:
        return value
    value = " ".join(value.split())
    if not value:
        raise ValueError("Must not be empty")
    return value


def _options(value: Optional[list[str]]) -> Optional[list[str]]:
    if value is None:
        return value
    cleaned = [" ".join(item.split()) for item in value]
    if any(not item or len(item) > 80 for item in cleaned):
        raise ValueError("Each choice: 1 to 80 characters")
    if len({item.casefold() for item in cleaned}) != len(cleaned):
        raise ValueError("Choices must differ")
    return cleaned


class ClientFieldCreate(InputModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(max_length=80)
    kind: ClientFieldKind
    # choices of a select or multiselect field
    options: Optional[list[str]] = Field(default=None, max_length=MAX_OPTIONS)
    required: bool = False
    in_card: bool = True
    in_visit: bool = False
    # asked in the public booking form; the guest sees the label and the choices
    in_booking: bool = False
    # role refs that see the field (D1.4); empty = everyone in the salon
    visible_roles: list[str] = Field(default_factory=list, max_length=20)

    _label = field_validator("label")(_label)
    _options = field_validator("options")(_options)


class ClientFieldUpdate(InputModel):
    """The type stays: values already saved were checked against it."""
    model_config = ConfigDict(extra="forbid")

    label: Optional[str] = Field(default=None, max_length=80)
    options: Optional[list[str]] = Field(default=None, max_length=MAX_OPTIONS)
    required: Optional[bool] = None
    in_card: Optional[bool] = None
    in_visit: Optional[bool] = None
    in_booking: Optional[bool] = None
    position: Optional[int] = Field(default=None, ge=0, le=1000)
    visible_roles: Optional[list[str]] = Field(default=None, max_length=20)

    _label = field_validator("label")(_label)
    _options = field_validator("options")(_options)


class ClientFieldOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    label: str
    kind: ClientFieldKind
    options: Optional[list[str]] = None
    required: bool
    in_card: bool
    in_visit: bool
    in_booking: bool
    position: int
    # always a list in answers; optional in the contract so older clients' shapes still fit
    visible_roles: Optional[list[str]] = None

    @field_validator("visible_roles", mode="before")
    @classmethod
    def _no_roles_is_everyone(cls, value):
        return value or []


class PublicClientFieldOut(BaseModel):
    """What a guest sees of a booking field: no salon id, no position, no other flags."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    label: str
    kind: ClientFieldKind
    options: Optional[list[str]] = None
    required: bool


class ClientFieldValueOut(BaseModel):
    field_id: int
    # text, number, choice, list of choices, ISO date or date-time, true/false, or for a file
    # {filename, content_type, size_bytes, uploaded_at, url} - by the field's kind
    value: Any


class ClientFieldValuesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # field id -> value; null or empty clears the value
    values: dict[str, Any] = Field(max_length=100)
