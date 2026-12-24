"""Contract for the owner-facing CRM import wizard.

The wizard deliberately has explicit steps: upload, mapping, preview, confirmation.
A preview is always computed from stored rows and never writes to clients or visits,
and a confirmation must name the exact source hash, mapping version and preview it
was prepared from.
"""
import re
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.api.core.client_fields import MAX_FIELDS
from app.schemas.base import InputModel
from app.schemas.datetimes import UtcDatetime
from app.schemas.errors import invalid_choice

DuplicatePolicy = Literal["skip", "update", "create"]
ImportStatus = Literal[
    "uploaded",
    "mapped",
    "previewed",
    "importing",
    "completed",
    "completed_with_errors",
    "failed",
]
RowStatus = Literal["pending", "valid", "error", "imported", "skipped", "failed"]


MAPPING_TARGETS = (
    "full_name",
    "last_name",
    "phone",
    "email",
    # extra numbers of the same client, all optional
    "phone2",
    "phone3",
    "phone4",
    "phone5",
    "birth_date",
    "gender",
    "language",
    "client_note",
    "client_tags",
    "visit_date",
    "visit_service",
    "visit_specialist",
    "visit_price",
    "visit_status",
    "visit_payment_method",
    "visit_duration",
    "visit_note",
)
VISIT_TARGETS = tuple(target for target in MAPPING_TARGETS if target.startswith("visit_"))


class ImportRowClient(BaseModel):
    full_name: str
    phone: Optional[str] = None
    email: Optional[str] = None
    extra_phones: list[str] = []
    birth_date: Optional[date] = None
    gender: Optional[str] = None
    language: Optional[str] = None
    note: Optional[str] = None
    tags: list[str] = []


class ImportRowVisitItem(BaseModel):
    """One service of a visit that the file lists as several (Altegio joins them with ##)."""
    service_id: Optional[int] = None
    service_name: Optional[str] = None
    price: Optional[float] = None
    duration_minutes: Optional[int] = None
    creates_service: bool = False


class ImportRowVisit(BaseModel):
    date_start: UtcDatetime
    service_id: Optional[int] = None
    service_name: Optional[str] = None
    specialist_id: int
    specialist_name: Optional[str] = None
    price: Optional[float] = None
    status: str
    payment_method: Optional[str] = None
    creates_service: bool = False
    duration_minutes: Optional[int] = None
    items: list[ImportRowVisitItem] = []
    note: Optional[str] = None
    # the client already has a visit with this start (in the CRM or a row above): none is created
    exists: bool = False


class ImportRowOut(BaseModel):
    row_number: int
    status: RowStatus
    action: Optional[str] = None
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    client_id: Optional[int] = None
    visit_id: Optional[int] = None
    client: Optional[ImportRowClient] = None
    visit: Optional[ImportRowVisit] = None


class ImportBatchOut(BaseModel):
    id: int
    status: ImportStatus
    source_filename: str
    source_hash: str
    content_type: Optional[str] = None
    headers: list[str]
    column_signature: str
    mapping: Optional[dict[str, str]] = None
    suggested_mapping: dict[str, str] = Field(default_factory=dict)
    mapping_version: int
    preview_version: int
    preview_currency: Optional[str] = Field(None, description="R27: the salon currency of the last preview")
    duplicate_policy: DuplicatePolicy
    row_count: int
    valid_count: int
    error_count: int
    create_count: int
    update_count: int
    skip_count: int
    created_count: int
    updated_count: int
    skipped_count: int
    failed_count: int = 0
    last_checkpoint: int
    timezone: str
    currency: str
    created_at: UtcDatetime
    updated_at: UtcDatetime
    previewed_at: Optional[UtcDatetime] = None
    confirmed_at: Optional[UtcDatetime] = None
    finished_at: Optional[UtcDatetime] = None
    source_expires_at: Optional[UtcDatetime] = None


class ImportMappingIn(InputModel):
    # the built-in targets plus one "field:<id>" per salon client field
    mapping: dict[str, str] = Field(..., max_length=len(MAPPING_TARGETS) + MAX_FIELDS)

    @field_validator("mapping")
    @classmethod
    def known_targets(cls, value):
        # "field:<id>" is checked against the salon's fields by the import service
        unknown = sorted(t for t in set(value) - set(MAPPING_TARGETS) if not re.fullmatch(r"field:\d{1,9}", t))
        if unknown:
            raise invalid_choice(list(MAPPING_TARGETS), "Mapping field")
        return value


class ImportPreviewIn(InputModel):
    duplicate_policy: DuplicatePolicy = "skip"


class ImportConfirmIn(InputModel):
    source_hash: str = Field(..., min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")
    mapping_version: int = Field(..., ge=1)
    preview_version: int = Field(..., ge=1)
    duplicate_policy: DuplicatePolicy


class ImportSummary(BaseModel):
    """Result of a confirmation call; repeated calls return the same stored state."""

    batch: ImportBatchOut
    already_completed: bool = False


def visit_preview_from_json(value: Optional[dict]) -> Optional[ImportRowVisit]:
    if not isinstance(value, dict) or not value.get("date_start"):
        return None
    try:
        start = datetime.fromisoformat(str(value["date_start"]))
    except ValueError:
        return None
    return ImportRowVisit(
        date_start=start,
        service_id=value.get("service_id"),
        service_name=value.get("service_name"),
        specialist_id=value.get("specialist_id") or 0,
        specialist_name=value.get("specialist_name"),
        price=value.get("price"),
        status=value.get("status") or "completed",
        payment_method=value.get("payment_method"),
        creates_service=bool(value.get("creates_service")),
        duration_minutes=value.get("duration_minutes"),
        note=value.get("note"),
        exists=bool(value.get("exists")),
        items=[ImportRowVisitItem(**{key: item.get(key) for key in ImportRowVisitItem.model_fields
                                     if item.get(key) is not None})
               for item in value.get("items") or [] if isinstance(item, dict)],
    )


class CatalogImportRowOut(BaseModel):
    """One source row: what importing it does, or why it cannot be taken (codes, never cell values)."""
    row_number: int
    key: Optional[str] = None
    action: Literal["create", "update", "unchanged", "error"]
    errors: list[str] = []


class CatalogImportCounts(BaseModel):
    create: int = 0
    update: int = 0
    unchanged: int = 0
    error: int = 0


class CatalogImportOut(BaseModel):
    kind: str
    applied: bool
    columns: dict[str, str] = Field(description="target field -> the file's column it was read from")
    counts: CatalogImportCounts
    rows: list[CatalogImportRowOut]
