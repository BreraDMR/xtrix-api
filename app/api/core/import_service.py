"""Safe CSV/XLSX import of clients and their visit history.

The service is split along the wizard's steps so every step can be tested on its own:
parsing never writes CRM data, preview only updates the batch checkpoint, and execution
commits one source row at a time. A repeated confirmation resumes from the last
committed row instead of creating a second client or visit.

Only mapped columns are ever copied into the CRM. Unmapped columns (including medical
notes a previous CRM might have exported) stay in the private source blob, which is
dropped after 24 hours or as soon as the batch finishes.
"""
from __future__ import annotations

import csv
from contextlib import contextmanager
import hashlib
import io
import json
import os
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from sqlalchemy import cast, func, or_, text
from sqlalchemy.dialects.postgresql import JSONB
from pydantic_core import PydanticCustomError
from sqlalchemy.orm import Session

from app.api.core.client_language import default_client_language, phone_language, salon_timezone
from app.api.core.clock import utcnow
from app.api.core.logger import get_logger
from app.api.core.permissions import get_staff_record
from app.api.core import client_contacts
from app.api.core import client_tags as client_tags_core
from app.api.core import visit_chain
from app.api.core.security import validate_email, validate_phone
from app.db.models.business import Business
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.client_note import ClientNote
from app.db.models.client_specialist_relation import ClientSpecialistRelation
from app.db.models.import_batch import ImportBatch, ImportRow
from app.db.models.service import Service
from app.db.models.user import User
from app.db.models.user_preferences import UserPreferences
from app.db.models.visit import Visit
from app.db.session import engine as db_engine, SessionLocal
from app.api.core import client_fields as client_fields_core
from app.db.models.client_field import ClientField, ClientFieldValue
from app.schemas.client_profile import MAX_TAG_LENGTH, MAX_TAGS, clean_tag
from app.schemas.import_batch import MAPPING_TARGETS
from app.schemas.visit import VISIT_PAYMENT_METHODS

logger = get_logger("import")

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_ROWS = 5_000
MAX_COLUMNS = 50
MAX_CELL_CHARS = 2_000
SOURCE_RETENTION_HOURS = 24
MAX_PRICE = 100_000_000
DEFAULT_DURATION_MINUTES = 60
VISIT_STATUSES = ("planned", "completed", "cancelled", "in_progress", "no_show")
PAYMENT_METHODS = VISIT_PAYMENT_METHODS
GENDERS = ("male", "female", "other")
LANGUAGES = ("en", "ru", "cs", "pl", "de")
SAMPLE_COLUMNS = [
    "Name",
    "Phone",
    "Email",
    "Birth date",
    "Gender",
    "Language",
    "Visit date",
    "Service",
    "Specialist",
    "Price",
    "Visit status",
    "Payment method",
]

_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "full_name": ("name", "full name", "client", "client name", "имя", "фио", "jméno", "cele jmeno",
                  "first name", "firstname", "given name", "krestni jmeno", "imie", "vorname"),
    # Altegio keeps the surname apart, most exports have "Last name"; it is added to the name
    "last_name": ("surname", "last name", "lastname", "family name", "фамилия", "prijmeni", "nazwisko",
                  "nachname"),
    "phone": ("phone", "phone number", "telephone", "tel", "тел", "телефон", "telefon", "client phone number",
              "client phone"),
    "email": ("email", "e mail", "mail", "почта", "imejl", "e mailova adresa"),
    **{
        # Altegio's export calls the second number "Additional phone"
        f"phone{n}": (f"phone {n}", f"phone{n}", f"tel {n}", f"телефон {n}", f"telefon {n}")
        + (("additional phone",) if n == 2 else ())
        for n in range(2, 6)
    },
    "birth_date": (
        "birth date",
        "birthday",
        "date of birth",
        "dob",
        "дата рождения",
        "datum narozeni",
    ),
    "gender": ("gender", "sex", "пол", "pohlavi"),
    "language": ("language", "locale", "язык", "jazyk"),
    # Altegio's client categories; Xtrix's own client export writes "Tags"
    "client_tags": ("tags", "tag", "categories", "category", "client categories", "labels", "теги", "метки",
                    "категории", "stitky", "kategorie", "tagi", "etykiety", "schlagworter"),
    # "Comment" is guessed for the visit when the file has visits, else for the client (suggest_mapping)
    "client_note": ("client note", "client comment", "note", "notes", "comment", "comments", "заметка",
                    "комментарий", "poznamka", "komentar", "komentarz", "uwagi", "notiz", "kommentar"),
    "visit_date": (
        "visit date",
        "date",
        "visit datetime",
        "date start",
        "дата визита",
        "дата",
        "datum navstevy",
    ),
    "visit_service": ("service", "service name", "услуга", "sluzba"),
    "visit_specialist": ("specialist", "master", "employee", "специалист", "мастер", "specialista",
                         "team member name", "team member"),
    "visit_price": ("price", "amount", "total", "стоимость", "цена", "cena", "service price"),
    "visit_status": ("visit status", "status", "статус", "stav", "appointment status"),
    "visit_payment_method": (
        "payment method",
        "payment",
        "оплата",
        "способ оплаты",
        "platba",
    ),
    "visit_duration": ("duration", "visit duration", "service duration", "length", "длительность",
                       "продолжительность", "delka", "doba trvani", "trvani", "czas trwania", "dauer"),
    "visit_note": ("visit note", "visit comment", "appointment comment", "note", "notes", "comment", "comments",
                   "заметка", "комментарий", "poznamka", "komentar", "komentarz", "uwagi", "notiz", "kommentar"),
}
_HEADER_SPACES = re.compile(r"\s+")
_DAY_MONTH_ONLY = re.compile(r"\d{1,2}[-./]\d{1,2}[-./]?")
_PHONE_SEPARATORS = re.compile(r"[\s\-()./]")
# Altegio writes sex as M/F or 1/2 (0 = not set)
_GENDER_CODES = {"m": "male", "f": "female", "1": "male", "2": "female", "0": None}
_NON_DIGITS = re.compile(r"\D")
_TAG_SEPARATORS = re.compile(r"[,;|]")
# Altegio: several services of one appointment are joined by ## (prices sometimes by a single #)
_ALTEGIO_SPLIT = re.compile(r"#{1,2}")
# a visit takes no more services than one made by hand (VisitCreate.items)
MAX_VISIT_SERVICES = 20
MAX_DURATION_MINUTES = 24 * 60
# a plain number above this is seconds (Altegio writes 3600 for an hour), below it minutes
_DURATION_SECONDS_FROM = 480
_DURATION_CLOCK = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}))?")
# Altegio appointment status, as a number or as text; "pending" and "confirmed" are both still planned
_VISIT_STATUS_CODES = {
    "-1": "no_show", "no-show": "no_show", "no show": "no_show", "0": "planned", "pending": "planned",
    "1": "completed", "arrived": "completed", "2": "planned", "confirmed": "planned",
}


class ImportFileError(Exception):
    """A whole-file problem; the endpoint turns the code into a localized 4xx."""

    def __init__(self, code: str, status_code: int = 422):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


class ImportRowError(Exception):
    """A single source row problem, stored on the row and never echoed with cell values."""

    def __init__(self, code: str, detail: Optional[str] = None):
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class ImportScope:
    business_id: Optional[int] = None
    owner_user_id: Optional[int] = None
    timezone: str = "UTC"
    currency: str = "EUR"


@dataclass
class ParsedRow:
    row_number: int
    values: list[Optional[str]]
    error_code: Optional[str] = None


@dataclass
class Lookups:
    client_ids_by_phone: dict[str, set[int]] = field(default_factory=dict)
    client_ids_by_email: dict[str, set[int]] = field(default_factory=dict)
    service_ids_by_name: dict[str, list[int]] = field(default_factory=dict)
    specialists: list[User] = field(default_factory=list)
    specialist_ids_by_email: dict[str, list[int]] = field(default_factory=dict)
    specialist_ids_by_name: dict[str, list[int]] = field(default_factory=dict)
    # current (phone, email) per client, so a preview can replay an update the way execution does
    client_contacts: dict[int, tuple[Optional[str], Optional[str]]] = field(default_factory=dict)
    # every phone/email key a client is indexed under above, so an update can re-index it
    client_keys: dict[int, tuple[set[str], set[str]]] = field(default_factory=dict)
    # the salon's own client fields (D1.3), mapped as "field:<id>"
    client_fields: dict[int, ClientField] = field(default_factory=dict)
    # per client: visit start (ISO, UTC) -> visit id (None for a row the preview only plans), loaded lazily
    visit_starts: dict[int, dict[str, Optional[int]]] = field(default_factory=dict)


@dataclass
class PreviewCounts:
    valid: int = 0
    errors: int = 0
    create: int = 0
    update: int = 0
    skip: int = 0


def safe_filename(value: Optional[str], fallback: str = "import") -> str:
    name = str(value or "").replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    name = os.path.basename(name)[:255]
    return name or fallback


def _normalize_header(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _HEADER_SPACES.sub(" ", text.strip()).casefold()


def _normalize_name(value: str) -> str:
    return _HEADER_SPACES.sub(" ", value.strip()).casefold()


def _column_signature(headers: Iterable[str]) -> str:
    joined = "\x1f".join(_normalize_header(header) for header in headers)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _row_key(row_number: int, values: list[Optional[str]]) -> str:
    payload = json.dumps([row_number, values], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


FIELD_TARGET_PREFIX = "field:"


def field_target_id(target: str) -> Optional[int]:
    """The client field id of a "field:<id>" target, or None for the built-in targets."""
    if not isinstance(target, str) or not target.startswith(FIELD_TARGET_PREFIX):
        return None
    rest = target[len(FIELD_TARGET_PREFIX):]
    return int(rest) if rest.isdigit() else None


def active_client_fields(db: Session, business_id: Optional[int]) -> dict[int, ClientField]:
    if business_id is None:
        return {}
    # a file field is filled by an upload in the card, not from a table cell
    rows = db.query(ClientField).filter(ClientField.business_id == business_id, ClientField.archived_at.is_(None),
                                        ClientField.kind != client_fields_core.FILE_KIND)
    return {row.id: row for row in rows}


def suggest_mapping(
    headers: list[str], previous: Optional[dict[str, str]] = None, field_labels: Optional[dict[int, str]] = None,
) -> dict[str, str]:
    """Aliases give a first guess; a saved profile for the same header signature wins.

    The salon's own fields are guessed by their label.
    """
    by_key = {_normalize_header(header): header for header in headers}
    field_labels = field_labels or {}
    result: dict[str, str] = {}
    if isinstance(previous, dict):
        for target, header in previous.items():
            known = target in MAPPING_TARGETS or field_target_id(target) in field_labels
            if known and header in headers:
                result[target] = header
    for target in MAPPING_TARGETS:
        if target in result:
            continue
        for alias in _FIELD_ALIASES[target]:
            header = by_key.get(_normalize_header(alias))
            if header is not None:
                result[target] = header
                break
    # one comment column: the visit's in a visit history file, otherwise the client's
    if result.get("client_note") is not None and result.get("client_note") == result.get("visit_note"):
        has_visits = any(target.startswith("visit_") and target != "visit_note" for target in result)
        result.pop("client_note" if has_visits else "visit_note")
    used = set(result.values())
    for field_id, label in field_labels.items():
        target = f"{FIELD_TARGET_PREFIX}{field_id}"
        header = by_key.get(_normalize_header(label))
        if target not in result and header is not None and header not in used:
            result[target] = header
            used.add(header)
    return result


def validate_mapping(
    mapping: dict[str, str], headers: list[str], field_ids: Iterable[int] = (),
) -> dict[str, str]:
    field_ids = set(field_ids)
    if not isinstance(mapping, dict) or not mapping:
        raise ImportFileError("import_mapping_required")
    by_key: dict[str, list[str]] = {}
    for header in headers:
        by_key.setdefault(_normalize_header(header), []).append(header)
    result: dict[str, str] = {}
    used: set[str] = set()
    for target, header in mapping.items():
        if target not in MAPPING_TARGETS and field_target_id(target) not in field_ids:
            raise ImportFileError("import_mapping_unknown_field")
        if not isinstance(header, str) or not header.strip():
            raise ImportFileError("import_mapping_unknown_column")
        exact = header if header in headers else None
        if exact is None:
            candidates = by_key.get(_normalize_header(header), [])
            if len(candidates) != 1:
                raise ImportFileError("import_mapping_unknown_column")
            exact = candidates[0]
        if exact in used:
            raise ImportFileError("import_mapping_duplicate_column")
        used.add(exact)
        result[target] = exact
    if "full_name" not in result:
        raise ImportFileError("import_mapping_required_field")
    return result


def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ") if value.time() != time.min else value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, time):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        # Excel keeps long digit strings such as phones as numbers: 420777100201.0
        return str(int(value))
    text = str(value).strip()
    return text or None


def _prepare_headers(raw_headers: list[Any]) -> list[str]:
    while raw_headers and _text(raw_headers[-1]) is None:
        raw_headers.pop()
    if not raw_headers:
        raise ImportFileError("import_file_empty")
    if len(raw_headers) > MAX_COLUMNS:
        raise ImportFileError("import_too_many_columns")
    headers: list[str] = []
    seen: set[str] = set()
    for value in raw_headers:
        text = _text(value)
        if text is None:
            raise ImportFileError("import_empty_header")
        text = _HEADER_SPACES.sub(" ", text)[:255]
        key = _normalize_header(text)
        if key in seen:
            raise ImportFileError("import_duplicate_headers")
        seen.add(key)
        headers.append(text)
    return headers


def _prepare_rows(
    raw_rows: list[tuple[int, list[Any]]],
    column_count: int,
    forced_errors: Optional[dict[int, str]] = None,
) -> list[ParsedRow]:
    forced_errors = forced_errors or {}
    result: list[ParsedRow] = []
    for row_number, raw_values in raw_rows:
        values: list[Any] = list(raw_values)
        error_code = None
        if len(values) > column_count:
            extra = [_text(value) for value in values[column_count:]]
            if any(value is not None for value in extra):
                error_code = "extra_columns"
            values = values[:column_count]
        if len(values) < column_count:
            values.extend([None] * (column_count - len(values)))
        cleaned: list[Optional[str]] = []
        for value in values:
            text = _text(value)
            if text is not None and len(text) > MAX_CELL_CHARS:
                error_code = error_code or "cell_too_long"
            cleaned.append(text)
        forced = forced_errors.get(row_number)
        if not any(value is not None for value in cleaned):
            if forced is None:
                continue
            error_code = error_code or forced
        elif forced is not None:
            error_code = error_code or forced
        result.append(ParsedRow(row_number=row_number, values=cleaned, error_code=error_code))
        if len(result) > MAX_ROWS:
            raise ImportFileError("import_too_many_rows")
    if not result:
        raise ImportFileError("import_file_empty")
    return result


def _detect_delimiter(sample: str) -> str:
    line = next((line for line in sample.splitlines() if line.strip()), "")
    counts = {delimiter: line.count(delimiter) for delimiter in (";", ",", "\t")}
    best = max(counts, key=counts.get)
    return best if counts[best] else ","


def _parse_csv(content: bytes) -> tuple[list[str], list[ParsedRow]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ImportFileError("import_encoding") from exc
    delimiter = _detect_delimiter(text)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    raw_headers: list[Any] = []
    raw_rows: list[tuple[int, list[Any]]] = []
    logical_row = 0
    try:
        for record in reader:
            if not any(str(cell).strip() for cell in record):
                continue
            logical_row += 1
            if logical_row == 1:
                raw_headers = list(record)
            else:
                raw_rows.append((logical_row, list(record)))
                if len(raw_rows) > MAX_ROWS:
                    raise ImportFileError("import_too_many_rows")
    except csv.Error as exc:
        # e.g. a single cell over the csv module's 128 KB field limit - a bad file, not a 500
        raise ImportFileError("import_malformed_file") from exc
    headers = _prepare_headers(raw_headers)
    return headers, _prepare_rows(raw_rows, len(headers))


def _parse_xlsx(content: bytes) -> tuple[list[str], list[ParsedRow]]:
    if b"vbaProject.bin" in content:
        raise ImportFileError("import_macros_not_allowed")
    try:
        workbook = load_workbook(
            io.BytesIO(content),
            read_only=True,
            data_only=False,
            keep_links=False,
        )
    except (InvalidFileException, OSError, KeyError, ValueError, TypeError, zipfile.BadZipFile) as exc:
        raise ImportFileError("import_malformed_file") from exc
    try:
        sheet = workbook.active
        raw_headers: list[Any] = []
        raw_rows: list[tuple[int, list[Any]]] = []
        formula_rows: set[int] = set()
        header_seen = False
        for cells in sheet.iter_rows():
            values = [cell.value for cell in cells]
            if not any(_text(value) is not None for value in values):
                continue
            has_formula = any(getattr(cell, "data_type", None) == "f" for cell in cells)
            if not header_seen:
                if has_formula:
                    raise ImportFileError("import_formula_not_allowed")
                raw_headers = values
                header_seen = True
                continue
            row_number = cells[0].row if cells else len(raw_rows) + 2
            if has_formula:
                # Never keep formula text as importable data; the row is reported instead.
                formula_rows.add(row_number)
                values = [None if getattr(cell, "data_type", None) == "f" else cell.value for cell in cells]
            raw_rows.append((row_number, values))
            if len(raw_rows) > MAX_ROWS:
                raise ImportFileError("import_too_many_rows")
        if not header_seen:
            raise ImportFileError("import_file_empty")
        headers = _prepare_headers(raw_headers)
        forced = {row_number: "formula_not_allowed" for row_number in formula_rows}
        return headers, _prepare_rows(raw_rows, len(headers), forced)
    finally:
        workbook.close()


def parse_file(content: bytes, filename: Optional[str]) -> tuple[list[str], list[ParsedRow], str]:
    if not content:
        raise ImportFileError("import_file_empty")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ImportFileError("import_file_too_large", status_code=413)
    clean_name = safe_filename(filename)
    extension = os.path.splitext(clean_name)[1].lower()
    if extension == ".xlsm":
        raise ImportFileError("import_macros_not_allowed")
    if extension == ".csv":
        headers, rows = _parse_csv(content)
    elif extension == ".xlsx":
        headers, rows = _parse_xlsx(content)
    else:
        raise ImportFileError("import_file_type")
    return headers, rows, clean_name


def scope_for(db: Session, user: User) -> ImportScope:
    """Owners run their business scope, a solo specialist their own clients; staff cannot import."""
    if user.role == "admin":
        if not user.business_id:
            raise ImportFileError("not_allowed", status_code=403)
        business_id = user.business_id
        owner_user_id = None
    elif (user.role in ("business_owner", "specialist")
          and user.employer_id is None and not get_staff_record(db, user)):
        business_id = user.business_id
        owner_user_id = None if business_id else user.id
    else:
        raise ImportFileError("not_allowed", status_code=403)
    timezone_name = "UTC"
    currency = "EUR"
    if business_id:
        business = db.query(Business).filter(Business.id == business_id).first()
        if business is None:
            raise ImportFileError("business_required", status_code=403)
        timezone_name = business.timezone or "UTC"
        currency = business.currency or "EUR"
    else:
        preferences = db.query(UserPreferences).filter(UserPreferences.user_id == user.id).first()
        if preferences and preferences.timezone:
            timezone_name = preferences.timezone
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        timezone_name = "UTC"
    return ImportScope(
        business_id=business_id,
        owner_user_id=owner_user_id,
        timezone=timezone_name,
        currency=currency,
    )


def scoped_query(db: Session, scope: ImportScope, model):
    query = db.query(model)
    if scope.business_id is not None:
        return query.filter(model.business_id == scope.business_id)
    return query.filter(model.owner_user_id == scope.owner_user_id)


def find_batch(db: Session, scope: ImportScope, batch_id: int) -> Optional[ImportBatch]:
    return scoped_query(db, scope, ImportBatch).filter(ImportBatch.id == batch_id).first()


def find_batch_by_source(db: Session, scope: ImportScope, source_hash: str) -> Optional[ImportBatch]:
    return (
        scoped_query(db, scope, ImportBatch)
        .filter(ImportBatch.source_hash == source_hash)
        .first()
    )


def previous_mapping(db: Session, scope: ImportScope, column_signature: str) -> Optional[dict[str, str]]:
    previous = (
        scoped_query(db, scope, ImportBatch)
        .filter(
            ImportBatch.column_signature == column_signature,
            ImportBatch.mapping.isnot(None),
        )
        .order_by(ImportBatch.created_at.desc(), ImportBatch.id.desc())
        .first()
    )
    return previous.mapping if previous and isinstance(previous.mapping, dict) else None


def create_batch(
    db: Session,
    scope: ImportScope,
    user: User,
    *,
    content: bytes,
    filename: Optional[str],
    content_type: Optional[str],
) -> ImportBatch:
    headers, parsed_rows, clean_name = parse_file(content, filename)
    source_hash = hashlib.sha256(content).hexdigest()
    existing = find_batch_by_source(db, scope, source_hash)
    if existing is not None:
        with _batch_lock(db, existing):
            expired = existing.source_blob is None or (
                existing.source_expires_at is not None and existing.source_expires_at <= utcnow())
            unfinished = existing.status in ("uploaded", "mapped", "previewed") and existing.confirmed_at is None
            # a finished import that left rows out ("skip the row" also leaves out the visit in it) opens again for them
            left_out = existing.status in ("completed", "completed_with_errors") and any(
                row.status != "imported" for row in existing.rows)
            if (expired and unfinished) or left_out:
                # Re-uploading the same source restores this batch, never duplicates CRM rows.
                by_number = {row.row_number: row for row in existing.rows if row.status != "imported"}
                if left_out:
                    parsed_rows = [parsed for parsed in parsed_rows if parsed.row_number in by_number]
                    existing.confirmed_at = existing.finished_at = None
                if set(by_number) != {row.row_number for row in parsed_rows}:
                    raise ImportFileError("import_preview_outdated", status_code=409)
                for parsed in parsed_rows:
                    row = by_number[parsed.row_number]
                    row.raw = {"values": parsed.values, "error": parsed.error_code}
                    row.client_data = row.visit_data = row.action = None
                    row.status = "pending"
                    row.error_code = parsed.error_code
                    row.error_detail = None
                existing.source_blob = content
                existing.source_expires_at = utcnow() + timedelta(hours=SOURCE_RETENTION_HOURS)
                existing.mapping_version += 1
                existing.preview_version = 0
                existing.previewed_at = None
                existing.status = "mapped" if existing.mapping else "uploaded"
                for field in ("valid_count", "error_count", "create_count", "update_count", "skip_count"):
                    setattr(existing, field, 0)
                db.commit()
                db.refresh(existing)
                return existing
        raise ImportSourceExists(existing)
    signature = _column_signature(headers)
    now = utcnow()
    batch = ImportBatch(
        business_id=scope.business_id,
        owner_user_id=scope.owner_user_id,
        source_hash=source_hash,
        source_filename=clean_name,
        content_type=(content_type or "")[:64] or None,
        source_blob=content,
        source_expires_at=now + timedelta(hours=SOURCE_RETENTION_HOURS),
        headers=headers,
        column_signature=signature,
        mapping=None,
        mapping_version=0,
        duplicate_policy="skip",
        status="uploaded",
        preview_version=0,
        row_count=len(parsed_rows),
        created_by=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(batch)
    db.flush()
    for parsed in parsed_rows:
        raw = {"values": parsed.values, "error": parsed.error_code}
        db.add(
            ImportRow(
                batch_id=batch.id,
                row_number=parsed.row_number,
                row_key=_row_key(parsed.row_number, parsed.values),
                raw=raw,
                status="pending",
                error_code=parsed.error_code,
            )
        )
    try:
        db.commit()
    except Exception:
        db.rollback()
        # The unique index is the final guard when two uploads race on the same file.
        existing = find_batch_by_source(db, scope, source_hash)
        if existing is not None:
            raise ImportSourceExists(existing)
        raise
    db.refresh(batch)
    return batch


class ImportSourceExists(Exception):
    def __init__(self, batch: ImportBatch):
        super().__init__("import_source_exists")
        self.batch = batch


def _previous_for_batch(db: Session, scope: ImportScope, batch: ImportBatch) -> Optional[dict[str, str]]:
    previous = (
        scoped_query(db, scope, ImportBatch)
        .filter(
            ImportBatch.column_signature == batch.column_signature,
            ImportBatch.id != batch.id,
            ImportBatch.mapping.isnot(None),
        )
        .order_by(ImportBatch.created_at.desc(), ImportBatch.id.desc())
        .first()
    )
    return previous.mapping if previous and isinstance(previous.mapping, dict) else None


def suggested_mapping(db: Session, scope: ImportScope, batch: ImportBatch) -> dict[str, str]:
    labels = {field_id: row.label for field_id, row in active_client_fields(db, scope.business_id).items()}
    return suggest_mapping(batch.headers or [], _previous_for_batch(db, scope, batch), labels)


def _clear_source(db: Session, batch: ImportBatch) -> None:
    batch.source_blob = None
    batch.source_expires_at = None
    db.query(ImportRow).filter(ImportRow.batch_id == batch.id).update(
        {ImportRow.raw: {}}, synchronize_session="fetch")


def _source_current(batch: ImportBatch) -> bool:
    return batch.source_blob is not None and (batch.source_expires_at is None or batch.source_expires_at > utcnow())


def expire_source(db: Session, batch: ImportBatch) -> None:
    if _source_current(batch):
        return
    try:
        with _batch_lock(db, batch):
            if not _source_current(batch):
                _clear_source(db, batch)
                db.commit()
    except ImportFileError as exc:
        if exc.code != "import_in_progress":
            raise


def purge_expired_sources() -> dict:
    """The regular worker also expires sources that nobody opens in the wizard."""
    with SessionLocal() as db:
        raw_kept = db.query(ImportRow.id).filter(
            ImportRow.batch_id == ImportBatch.id,
            cast(ImportRow.raw, JSONB) != text("'{}'::jsonb"),
        ).exists()
        batches = db.query(ImportBatch).filter(raw_kept, or_(
            ImportBatch.source_blob.is_(None), ImportBatch.source_expires_at <= utcnow(),
        )).order_by(ImportBatch.id).limit(1000).all()
        for batch in batches:
            expire_source(db, batch)
        return {"checked": len(batches)}


def _require_source(db: Session, batch: ImportBatch) -> None:
    if not _source_current(batch):
        _clear_source(db, batch)
        db.commit()
        raise ImportFileError("import_source_expired", status_code=409)


@contextmanager
def _batch_lock(db: Session, batch: ImportBatch):
    # Keep the same lock through per-row commits, using a dedicated connection.
    key = 7_400_000 + int(batch.id)
    connection = db_engine.connect()
    acquired = False
    try:
        acquired = bool(connection.execute(sa_lock, {"key": key}).scalar())
        if not acquired:
            raise ImportFileError("import_in_progress", status_code=409)
        db.refresh(batch)
        db.expire(batch, ["rows"])
        yield
    finally:
        if acquired:
            try:
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                connection.commit()
            except Exception:
                # A pooled session must never retain a lock after an unlock failure.
                connection.invalidate()
        connection.close()


sa_lock = text("SELECT pg_try_advisory_lock(:key)")


def save_mapping(db: Session, batch: ImportBatch, mapping: dict[str, str]) -> ImportBatch:
    with _batch_lock(db, batch):
        return _save_mapping_locked(db, batch, mapping)


def _save_mapping_locked(db: Session, batch: ImportBatch, mapping: dict[str, str]) -> ImportBatch:
    if batch.status not in ("uploaded", "mapped", "previewed"):
        raise ImportFileError("import_batch_locked", status_code=409)
    _require_source(db, batch)
    cleaned = validate_mapping(mapping, batch.headers or [], active_client_fields(db, batch.business_id))
    batch.mapping = cleaned
    batch.mapping_version = (batch.mapping_version or 0) + 1
    batch.preview_version = 0
    batch.status = "mapped"
    batch.previewed_at = None
    for row in batch.rows:
        if row.status == "imported":
            continue
        row.client_data = None
        row.visit_data = None
        row.action = None
        row.status = "pending"
        row.error_code = None
        row.error_detail = None
    db.commit()
    db.refresh(batch)
    return batch


def _parse_birth_date(text: Optional[str]) -> Optional[date]:
    if not text:
        return None
    value = text.strip()
    parsed = None
    if _DAY_MONTH_ONLY.fullmatch(value):
        # Altegio keeps birthdays without the year; a date needs one, the client still comes in
        return None
    for pattern in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            parsed = datetime.strptime(value, pattern).date()
            break
        except ValueError:
            continue
    if parsed is None:
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise ImportRowError("invalid_date", "birth_date") from exc
    if not date(1900, 1, 1) <= parsed <= date(2100, 12, 31):
        raise ImportRowError("invalid_date", "birth_date")
    return parsed


def _parse_visit_datetime(text: Optional[str], timezone_name: str) -> datetime:
    if not text:
        raise ImportRowError("required_field", "visit_date")
    value = text.strip().replace("Z", "+00:00")
    parsed: Optional[datetime] = None
    if re.match(r"^\d{4}-\d{2}-\d{2}", value):
        try:
            parsed = datetime.fromisoformat(value.replace(" ", "T", 1))
        except ValueError:
            parsed = None
    if parsed is None:
        for pattern in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
            try:
                parsed = datetime.strptime(value, pattern)
                break
            except ValueError:
                continue
    if parsed is None:
        raise ImportRowError("invalid_date", "visit_date")
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(dt_timezone.utc).replace(tzinfo=None)
    else:
        try:
            zone = ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, ValueError):
            zone = ZoneInfo("UTC")
        local = parsed.replace(tzinfo=zone)
        utc = local.astimezone(dt_timezone.utc)
        if utc.astimezone(zone).replace(tzinfo=None) != parsed:
            raise ImportRowError("invalid_date", "visit_date")
        # An ambiguous local time needs an explicit offset in the source file.
        if parsed.replace(tzinfo=zone, fold=0).utcoffset() != parsed.replace(tzinfo=zone, fold=1).utcoffset():
            raise ImportRowError("invalid_date", "visit_date")
        parsed = utc.replace(tzinfo=None)
    if not datetime(1900, 1, 1) <= parsed <= datetime(2100, 12, 31):
        raise ImportRowError("invalid_date", "visit_date")
    return parsed


def _parse_price(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    value = (
        text.replace("\u00a0", "")
        .replace(" ", "")
        .replace(",", ".")
    )
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", value):
        raise ImportRowError("invalid_price", "visit_price")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ImportRowError("invalid_price", "visit_price") from exc
    if amount < 0 or amount > MAX_PRICE:
        raise ImportRowError("invalid_price", "visit_price")
    return float(amount)


def _parse_visit_price(text: Optional[str]) -> Optional[float]:
    if not text or "#" not in text:
        return _parse_price(text)
    parts = [_parse_price(part) for part in _ALTEGIO_SPLIT.split(text) if part.strip()]
    total = sum(Decimal(str(part)) for part in parts if part is not None)
    if total > MAX_PRICE:
        raise ImportRowError("invalid_price", "visit_price")
    return float(total)


def _parse_duration(text: Optional[str]) -> Optional[int]:
    """Minutes from "45" (minutes), "3600" (Altegio's seconds) or "1:30" / "01:30:00" (hours and minutes)."""
    if not text:
        return None
    value = text.strip().replace(",", ".")
    clock = _DURATION_CLOCK.fullmatch(value)
    if clock:
        minutes = int(clock.group(1)) * 60 + int(clock.group(2))
    elif re.fullmatch(r"\d+(?:\.\d+)?", value):
        number = Decimal(value)
        minutes = int((number / 60 if number > _DURATION_SECONDS_FROM else number).to_integral_value())
    else:
        raise ImportRowError("invalid_duration", "visit_duration")
    if minutes < 1 or minutes > MAX_DURATION_MINUTES:
        raise ImportRowError("invalid_duration", "visit_duration")
    return minutes


def _split_parts(text: Optional[str]) -> list[str]:
    return [part.strip() for part in _ALTEGIO_SPLIT.split(text or "") if part.strip()]


def _split_minutes(total: int, weights: list[int]) -> list[int]:
    """Share one duration between services in proportion to their usual durations (the last takes the rest)."""
    whole = sum(weights)
    shares = [max(1, total * weight // whole) for weight in weights[:-1]]
    return [*shares, max(1, total - sum(shares))]


def _parse_visit_status(text: Optional[str]) -> Optional[str]:
    if text and text.strip().lower() in _VISIT_STATUS_CODES:
        return _VISIT_STATUS_CODES[text.strip().lower()]
    return _parse_choice(text, VISIT_STATUSES, "visit_status")


def _parse_choice(text: Optional[str], allowed: tuple[str, ...], field_name: str) -> Optional[str]:
    if not text:
        return None
    value = text.strip().lower()
    if value not in allowed:
        raise ImportRowError("invalid_choice", field_name)
    return value


def _row_value(values: list[Optional[str]], mapping: dict[str, str], headers: list[str], target: str) -> Optional[str]:
    header = mapping.get(target)
    if header is None:
        return None
    try:
        index = headers.index(header)
    except ValueError:
        return None
    if index >= len(values):
        return None
    return values[index]


_YES = {"yes", "y", "true", "1", "ano", "a", "да", "tak", "ja", "x", "+"}
_NO = {"no", "n", "false", "0", "ne", "нет", "nie", "nein", "-"}


def _field_from_text(field: ClientField, text: str) -> Any:
    """A cell as the field's kind expects it; client_fields.clean_value checks the result."""
    kind = field.kind
    if kind == "number":
        value = text.replace("\u00a0", "").replace(" ", "").replace(",", ".")
        try:
            number = float(value)
        except ValueError:
            return text
        return int(number) if number.is_integer() else number
    if kind == "checkbox":
        word = text.strip().casefold()
        return True if word in _YES else False if word in _NO else text
    if kind == "select":
        return next((option for option in field.options or [] if option.casefold() == text.strip().casefold()), text)
    if kind == "multiselect":
        picked = [part.strip() for part in re.split(r"[,;]", text) if part.strip()]
        return [next((o for o in field.options or [] if o.casefold() == part.casefold()), part) for part in picked]
    if kind == "date":
        for pattern in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                return datetime.strptime(text.strip(), pattern).date().isoformat()
            except ValueError:
                continue
        return text
    if kind == "datetime":
        for pattern in ("%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S"):
            try:
                return datetime.strptime(text.strip(), pattern).isoformat()
            except ValueError:
                continue
        return text.strip().replace(" ", "T", 1)
    return text


def _parse_field_values(values, mapping, headers, fields: dict[int, ClientField]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for target in mapping:
        field_id = field_target_id(target)
        if field_id is None or field_id not in fields:
            continue
        text = _row_value(values, mapping, headers, target)
        if text is None or not text.strip():
            continue
        try:
            result[str(field_id)] = client_fields_core.clean_value(
                fields[field_id], _field_from_text(fields[field_id], text))
        except client_fields_core.FieldValueError as exc:
            raise ImportRowError("invalid_field", target) from exc
    return result


def _import_phone(value: Optional[str]) -> Optional[str]:
    """International numbers written without the plus (Altegio: 420777123456, or 00420…) get it back.

    Shorter numbers stay as they are: a local ten-digit number would turn into another country.
    """
    if not value or not value.strip():
        return value
    text = value.strip()
    digits = _PHONE_SEPARATORS.sub("", text)
    if digits.startswith("00") and digits[2:].isdigit():
        return "+" + digits[2:]
    if digits.isdigit() and len(digits) >= 11:
        return "+" + digits
    return text


def _parse_gender(text: Optional[str]) -> Optional[str]:
    if text and text.strip().lower() in _GENDER_CODES:
        return _GENDER_CODES[text.strip().lower()]
    return _parse_choice(text, GENDERS, "gender")


def parse_client_values(
    values: list[Optional[str]], mapping: dict[str, str], headers: list[str],
    fields: Optional[dict[int, ClientField]] = None,
) -> dict[str, Any]:
    full_name = _HEADER_SPACES.sub(" ", _row_value(values, mapping, headers, "full_name") or "").strip()
    surname = _HEADER_SPACES.sub(" ", _row_value(values, mapping, headers, "last_name") or "").strip()
    # a file whose name column already holds the whole name keeps it as it is
    if surname and not full_name.casefold().endswith(surname.casefold()):
        full_name = f"{full_name} {surname}".strip()
    if not full_name:
        raise ImportRowError("required_field", "full_name")
    if len(full_name) > 255:
        raise ImportRowError("too_long", "full_name")
    data: dict[str, Any] = {"full_name": full_name}

    phone = _import_phone(_row_value(values, mapping, headers, "phone"))
    if phone:
        valid, _error = validate_phone(phone)
        if not valid:
            raise ImportRowError("invalid_phone", "phone")
        data["phone"] = phone

    extra_phones = []
    for n in range(2, 6):
        extra = _import_phone(_row_value(values, mapping, headers, f"phone{n}"))
        if extra and extra.strip():
            valid, _error = validate_phone(extra)
            if not valid:
                raise ImportRowError("invalid_phone", f"phone{n}")
            extra_phones.append(extra.strip())
    if extra_phones:
        data["extra_phones"] = extra_phones

    email = _row_value(values, mapping, headers, "email")
    if email:
        valid, _error = validate_email(email)
        if not valid:
            raise ImportRowError("invalid_email", "email")
        data["email"] = email.strip().lower()

    birth_date = _parse_birth_date(_row_value(values, mapping, headers, "birth_date"))
    if birth_date is not None:
        data["birth_date"] = birth_date.isoformat()

    gender = _parse_gender(_row_value(values, mapping, headers, "gender"))
    if gender:
        data["gender"] = gender
    raw_language = _row_value(values, mapping, headers, "language")
    # files exported before J1 say "cz" for Czech
    if isinstance(raw_language, str) and raw_language.strip().lower() == "cz":
        raw_language = "cs"
    language = _parse_choice(raw_language, LANGUAGES, "language")
    if language:
        data["language"] = language
    note = (_row_value(values, mapping, headers, "client_note") or "").strip()
    if note:
        data["note"] = note
    tags = _parse_tags(_row_value(values, mapping, headers, "client_tags"))
    if tags:
        data["tags"] = tags
    field_values = _parse_field_values(values, mapping, headers, fields or {})
    if field_values:
        data["fields"] = field_values
    return data


def _parse_tags(text: Optional[str]) -> list[str]:
    """Tags split by , ; or |, spelled like the card's (clean_tag), once each regardless of case."""
    result: list[str] = []
    for part in _TAG_SEPARATORS.split(text or ""):
        if not part.strip():
            continue
        try:
            tag = clean_tag(part)
        except PydanticCustomError as exc:
            raise ImportRowError("invalid_tag", "client_tags") from exc
        if len(tag) > MAX_TAG_LENGTH:
            raise ImportRowError("too_long", "client_tags")
        result = client_tags_core.edited(result, [tag])
    if len(result) > MAX_TAGS:
        raise ImportRowError("too_many_tags", "client_tags")
    return result


def normalize_phone(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    digits = _NON_DIGITS.sub("", value)
    return digits or None


def normalize_email(value: Optional[str]) -> Optional[str]:
    return value.strip().lower() if value else None


def load_lookups(db: Session, scope: ImportScope, user: User) -> Lookups:
    lookups = Lookups()
    if scope.business_id is not None:
        clients = (
            db.query(Client)
            .join(ClientBusinessRelation, ClientBusinessRelation.client_id == Client.id)
            .filter(
                ClientBusinessRelation.business_id == scope.business_id,
                Client.deleted_at.is_(None),
            )
            .distinct()
            .all()
        )
        services = (
            db.query(Service)
            .filter(Service.business_id == scope.business_id, Service.deleted_at.is_(None))
            .all()
        )
        lookups.specialists = (
            db.query(User)
            .filter(User.business_id == scope.business_id, User.deleted_at.is_(None))
            .all()
        )
    else:
        clients = (
            db.query(Client)
            .filter(Client.owner_id == scope.owner_user_id, Client.deleted_at.is_(None))
            .all()
        )
        services = (
            db.query(Service)
            .filter(Service.specialist_id == scope.owner_user_id, Service.deleted_at.is_(None))
            .all()
        )
        owner = db.query(User).filter(User.id == scope.owner_user_id).first()
        lookups.specialists = [owner] if owner else [user]

    for client in clients:
        lookups.client_contacts[client.id] = (client.contact_phone, client.contact_email)
        # every number and email of the card, not just the primary pair
        phones = {normalize_phone(client.contact_phone)} | {
            normalize_phone(c.value) for c in client.contacts if c.kind == "phone"}
        emails = {normalize_email(client.contact_email)} | {
            normalize_email(c.value) for c in client.contacts if c.kind == "email"}
        _index_client(lookups, client.id, {p for p in phones if p}, {e for e in emails if e})
    for service in services:
        name = _normalize_name(service.name or "")
        if name:
            lookups.service_ids_by_name.setdefault(name, []).append(service.id)
    for specialist in lookups.specialists:
        email = normalize_email(specialist.email)
        if email:
            lookups.specialist_ids_by_email.setdefault(email, []).append(specialist.id)
        name = _normalize_name(specialist.full_name or "")
        if name:
            lookups.specialist_ids_by_name.setdefault(name, []).append(specialist.id)
    lookups.client_fields = active_client_fields(db, scope.business_id)
    return lookups


def _index_client(lookups: Lookups, client_id: int, phones: set[str], emails: set[str]) -> None:
    old_phones, old_emails = lookups.client_keys.get(client_id, (set(), set()))
    for key in old_phones:
        _forget_contact(lookups.client_ids_by_phone, key, client_id)
    for key in old_emails:
        _forget_contact(lookups.client_ids_by_email, key, client_id)
    for key in phones:
        lookups.client_ids_by_phone.setdefault(key, set()).add(client_id)
    for key in emails:
        lookups.client_ids_by_email.setdefault(key, set()).add(client_id)
    lookups.client_keys[client_id] = (set(phones), set(emails))


def match_client(
    lookups: Lookups, phone: Optional[str], email: Optional[str], extra_phones: Iterable[str] = ()
) -> Optional[int]:
    # a phone shared by a family can point at several cards; an import can't tell them apart,
    # so that row stops with ambiguous_match instead of updating the wrong person
    matched: set[int] = set()
    for one in (phone, *extra_phones):
        phone_key = normalize_phone(one)
        if phone_key:
            matched.update(lookups.client_ids_by_phone.get(phone_key, set()))
    email_key = normalize_email(email)
    if email_key:
        matched.update(lookups.client_ids_by_email.get(email_key, set()))
    if len(matched) > 1:
        raise ImportRowError("ambiguous_match", "phone/email")
    return next(iter(matched)) if matched else None


def ensure_no_contact_conflict(
    lookups: Lookups,
    phone: Optional[str],
    email: Optional[str],
    exclude_client_id: int,
    extra_phones: Iterable[str] = (),
) -> None:
    for one in (phone, *extra_phones):
        phone_key = normalize_phone(one)
        if phone_key:
            others = lookups.client_ids_by_phone.get(phone_key, set()) - {exclude_client_id}
            if others:
                raise ImportRowError("contact_conflict", "phone")
    email_key = normalize_email(email)
    if email_key:
        others = lookups.client_ids_by_email.get(email_key, set()) - {exclude_client_id}
        if others:
            raise ImportRowError("contact_conflict", "email")


def decide_action(match_id: Optional[int], policy: str) -> str:
    if match_id is None:
        return "create"
    if policy == "skip":
        return "skip"
    if policy == "update":
        return "update"
    return "create"


def resolve_specialist(lookups: Lookups, value: Optional[str], default_id: int) -> tuple[int, str]:
    if not value:
        if not lookups.specialists:
            raise ImportRowError("unknown_specialist", "visit_specialist")
        chosen = next((item for item in lookups.specialists if item.id == default_id), None)
        if chosen is None:
            chosen = lookups.specialists[0]
        return chosen.id, chosen.full_name or ""
    text = value.strip()
    ids = lookups.specialist_ids_by_email.get(normalize_email(text) or "", [])
    if not ids:
        ids = lookups.specialist_ids_by_name.get(_normalize_name(text), [])
    if not ids:
        raise ImportRowError("unknown_specialist", "visit_specialist")
    if len(set(ids)) > 1:
        raise ImportRowError("ambiguous_specialist", "visit_specialist")
    chosen_id = ids[0]
    chosen = next((item for item in lookups.specialists if item.id == chosen_id), None)
    return chosen_id, (chosen.full_name if chosen else "") or ""


def resolve_service(lookups: Lookups, name: Optional[str]) -> tuple[Optional[int], bool]:
    if not name:
        return None, False
    ids = lookups.service_ids_by_name.get(_normalize_name(name), [])
    if len(set(ids)) > 1:
        raise ImportRowError("ambiguous_service", "visit_service")
    if ids:
        return ids[0], False
    return None, True


def parse_visit_values(
    values: list[Optional[str]],
    mapping: dict[str, str],
    headers: list[str],
    lookups: Lookups,
    scope: ImportScope,
    default_specialist_id: int,
    db: Session,
) -> Optional[dict[str, Any]]:
    has_any = any(
        _row_value(values, mapping, headers, target)
        for target in ("visit_date", "visit_service", "visit_specialist", "visit_price", "visit_status",
                       "visit_payment_method", "visit_duration", "visit_note")
    )
    if not has_any:
        return None
    start = _parse_visit_datetime(_row_value(values, mapping, headers, "visit_date"), scope.timezone)
    specialist_id, specialist_name = resolve_specialist(
        lookups, _row_value(values, mapping, headers, "visit_specialist"), default_specialist_id
    )
    service_text = _row_value(values, mapping, headers, "visit_service")
    # Altegio: several services of one visit joined by ## (a single # can be part of a name)
    names = [part.strip() for part in (service_text or "").split("##") if part.strip()]
    if len(names) > MAX_VISIT_SERVICES:
        raise ImportRowError("too_many_services", "visit_service")
    if any(len(name) > 255 for name in names):
        raise ImportRowError("too_long", "visit_service")
    price_text = _row_value(values, mapping, headers, "visit_price")
    price = _parse_visit_price(price_text)
    duration_text = _row_value(values, mapping, headers, "visit_duration")
    durations = [_parse_duration(part) for part in _split_parts(duration_text)]
    status = _parse_visit_status(_row_value(values, mapping, headers, "visit_status")) or "completed"
    payment_method = _parse_choice(
        _row_value(values, mapping, headers, "visit_payment_method"),
        PAYMENT_METHODS,
        "visit_payment_method",
    )
    data: dict[str, Any] = {
        "date_start": start.isoformat(),
        "specialist_id": specialist_id,
        "specialist_name": specialist_name,
        "status": status,
        "payment_method": payment_method,
        "price_from_file": price is not None,
        "note": (_row_value(values, mapping, headers, "visit_note") or "").strip() or None,
    }
    if len(names) > 1:
        prices = [_parse_price(part) for part in _split_parts(price_text)]
        per_price = len(prices) == len(names)
        per_duration = len(durations) == len(names)
        items = []
        for index, name in enumerate(names):
            service_id, creates_service = resolve_service(lookups, name)
            items.append({
                "service_id": service_id,
                "service_name": name,
                "creates_service": creates_service,
                "price": prices[index] if per_price else None,
                "duration_minutes": durations[index] if per_duration else None,
            })
        total_minutes = sum(durations) if durations else None
        if durations and not per_duration and len(durations) > 1:
            raise ImportRowError("invalid_duration", "visit_duration")
        if total_minutes is not None and total_minutes > MAX_DURATION_MINUTES:
            raise ImportRowError("invalid_duration", "visit_duration")
        services = [db.get(Service, item["service_id"]) if item["service_id"] else None for item in items]
        lines = _item_lines(items, services, specialist_id, total_minutes, price is not None)
        known = visit_chain.total_price(lines)
        data.update({
            "service_id": items[0]["service_id"],
            "service_name": " + ".join(line.service_name for line in lines if line.service_name),
            "price": price if price is not None else (float(known) if known is not None else None),
            "creates_service": any(item["creates_service"] for item in items),
            "items": items,
            "file_minutes": total_minutes,
            "duration_minutes": visit_chain.total_minutes(lines),
        })
        return data
    if len(durations) > 1:
        raise ImportRowError("invalid_duration", "visit_duration")
    service_name = names[0] if names else None
    service_id, creates_service = resolve_service(lookups, service_name)
    service = db.get(Service, service_id) if service_id else None
    if price is None and service is not None:
        price = service.price
    file_minutes = durations[0] if durations else None
    duration = file_minutes or (service.duration_minutes if service and service.duration_minutes else None) \
        or DEFAULT_DURATION_MINUTES
    data.update({
        "service_id": service_id,
        "service_name": (service.name if service is not None else service_name),
        "price": price,
        "creates_service": creates_service,
        "file_minutes": file_minutes,
        "duration_minutes": duration,
    })
    return data


def _item_lines(
    items: list[dict[str, Any]],
    services: list[Optional[Service]],
    specialist_id: int,
    file_minutes: Optional[int],
    total_from_file: bool,
) -> list[visit_chain.ChainLine]:
    """The services of one imported visit, back to back, done by the visit's master.

    Durations: each service's own from the file, else one total from the file shared in proportion to
    the catalogue durations, else the catalogue. Prices: each service's own from the file; one total from
    the file stays only on the visit (splitting it would invent prices); nothing in the file - the catalogue.
    """
    usual = [(service.duration_minutes if service is not None and service.duration_minutes else None)
             or DEFAULT_DURATION_MINUTES for service in services]
    if all(item.get("duration_minutes") for item in items):
        minutes = [int(item["duration_minutes"]) for item in items]
    elif file_minutes:
        minutes = _split_minutes(int(file_minutes), usual)
    else:
        minutes = usual
    lines = []
    for item, service, length in zip(items, services, minutes):
        if item.get("price") is not None:
            price = item["price"]
        elif total_from_file or service is None:
            price = None
        else:
            price = service.price
        lines.append(visit_chain.ChainLine(
            service_id=service.id if service is not None else None,
            specialist_id=specialist_id,
            service_name=service.name if service is not None else item.get("service_name"),
            price=visit_chain.money(price),
            duration_minutes=length,
        ))
    return lines


def build_preview(db: Session, batch: ImportBatch, scope: ImportScope, user: User, policy: str) -> ImportBatch:
    with _batch_lock(db, batch):
        return _build_preview_locked(db, batch, scope, user, policy)


def _simulated_outcome(
    lookups: Lookups, action: str, match_id: Optional[int], client_data: dict[str, Any], new_id: int
) -> Optional[RowOutcome]:
    """What execution will later learn from this row, without touching the CRM.

    A history file repeats one client on many rows. Execution sees the client created a few
    rows above, so the preview has to see it too - otherwise the owner approves "create"
    and the import quietly skips or updates instead.
    """
    phone, email = client_data.get("phone"), client_data.get("email")
    extras = {normalize_phone(p) for p in client_data.get("extra_phones") or []}
    if action == "create":
        phones = ({normalize_phone(phone)} | extras) - {None}
        return RowOutcome(action="create", client_id=new_id, new_phone=phone, new_email=email,
                          phone_keys=phones, email_keys={normalize_email(email)} - {None})
    if action == "update" and match_id is not None:
        old_phone, old_email = lookups.client_contacts.get(match_id, (None, None))
        phones, emails = (set(keys) for keys in lookups.client_keys.get(match_id, (set(), set())))
        # same as client_contacts.sync_from_columns: a new primary takes the old primary's place
        # unless the card already had that number
        if phone and normalize_phone(phone) not in phones:
            phones.discard(normalize_phone(old_phone))
        if email and normalize_email(email) not in emails:
            emails.discard(normalize_email(old_email))
        phones = (phones | {normalize_phone(phone)} | extras) - {None}
        emails = (emails | {normalize_email(email)}) - {None}
        return RowOutcome(
            action="update",
            client_id=match_id,
            old_phone=old_phone,
            old_email=old_email,
            new_phone=phone or old_phone,
            new_email=email or old_email,
            phone_keys=phones,
            email_keys=emails,
        )
    return None


def _build_preview_locked(
    db: Session,
    batch: ImportBatch,
    scope: ImportScope,
    user: User,
    policy: str,
) -> ImportBatch:
    if batch.status not in ("uploaded", "mapped", "previewed"):
        raise ImportFileError("import_batch_locked", status_code=409)
    _require_source(db, batch)
    lookups = load_lookups(db, scope, user)
    mapping = validate_mapping(batch.mapping or {}, batch.headers or [], lookups.client_fields)
    counts = PreviewCounts()
    headers = batch.headers or []
    # rows are replayed in the same order execution uses; new clients get negative stand-in ids
    simulated_client_id = 0
    for row in sorted(batch.rows, key=lambda item: item.row_number):
        if row.status == "imported":
            # in since an earlier round of the same file
            continue
        row.client_data = None
        row.visit_data = None
        row.action = None
        row.error_code = None
        row.error_detail = None
        raw_error = row.raw.get("error") if isinstance(row.raw, dict) else None
        values = row.raw.get("values") if isinstance(row.raw, dict) else row.raw
        if raw_error:
            row.status = "error"
            row.error_code = raw_error
            counts.errors += 1
            continue
        try:
            if not isinstance(values, list):
                raise ImportRowError("malformed_row")
            client_data = parse_client_values(values, mapping, headers, lookups.client_fields)
            extra_phones = client_data.get("extra_phones") or []
            match_id = match_client(lookups, client_data.get("phone"), client_data.get("email"), extra_phones)
            action = decide_action(match_id, policy)
            if action == "update" and match_id is not None:
                ensure_no_contact_conflict(
                    lookups,
                    client_data.get("phone"),
                    client_data.get("email"),
                    match_id,
                    extra_phones,
                )
            visit_data = parse_visit_values(
                values,
                mapping,
                headers,
                lookups,
                scope,
                user.id,
                db,
            )
        except ImportRowError as exc:
            row.status = "error"
            row.error_code = exc.code
            row.error_detail = exc.detail
            counts.errors += 1
            continue
        row.action = action
        row.status = "valid"
        if action == "create":
            simulated_client_id -= 1
        # a skipped client gets no visit; otherwise the same start for the same client is the same visit
        if visit_data and action != "skip":
            target_id = simulated_client_id if action == "create" else match_id
            if target_id is not None:
                starts = _client_visit_starts(db, scope, lookups, target_id)
                visit_data["exists"] = visit_data["date_start"] in starts
                starts.setdefault(visit_data["date_start"], None)
        row.client_data = client_data
        row.visit_data = visit_data
        outcome = _simulated_outcome(lookups, action, match_id, client_data, simulated_client_id)
        if outcome is not None:
            apply_row_outcome(lookups, outcome)
        counts.valid += 1
        if action == "create":
            counts.create += 1
        elif action == "update":
            counts.update += 1
        else:
            counts.skip += 1
    batch.duplicate_policy = policy
    batch.preview_version = (batch.preview_version or 0) + 1
    batch.preview_currency = scope.currency if scope.business_id else None
    batch.previewed_at = utcnow()
    batch.status = "previewed"
    batch.valid_count = counts.valid
    batch.error_count = counts.errors
    batch.create_count = counts.create
    batch.update_count = counts.update
    batch.skip_count = counts.skip
    batch.updated_at = utcnow()
    db.commit()
    db.refresh(batch)
    return batch


def _ensure_relations(db: Session, scope: ImportScope, user: User, client_id: int) -> None:
    if scope.business_id is None:
        return
    business_relation = (
        db.query(ClientBusinessRelation)
        .filter(
            ClientBusinessRelation.client_id == client_id,
            ClientBusinessRelation.business_id == scope.business_id,
        )
        .first()
    )
    if business_relation is None:
        db.add(ClientBusinessRelation(client_id=client_id, business_id=scope.business_id))
        db.flush()
    specialist_relation = (
        db.query(ClientSpecialistRelation)
        .filter(
            ClientSpecialistRelation.client_id == client_id,
            ClientSpecialistRelation.specialist_id == user.id,
            ClientSpecialistRelation.business_id == scope.business_id,
        )
        .first()
    )
    if specialist_relation is None:
        db.add(
            ClientSpecialistRelation(
                client_id=client_id,
                specialist_id=user.id,
                business_id=scope.business_id,
            )
        )
        db.flush()


def _apply_client_values(client: Client, data: dict[str, Any]) -> None:
    if data.get("full_name"):
        client.full_name = data["full_name"]
    if data.get("phone"):
        client.contact_phone = data["phone"]
    if data.get("email"):
        client.contact_email = data["email"]
    if data.get("birth_date"):
        client.birth_date = date.fromisoformat(data["birth_date"])
    if data.get("gender"):
        client.gender = data["gender"]
    if data.get("language"):
        client.language = data["language"]


def _default_language(db: Session, scope: ImportScope, user: User) -> str:
    # one lookup per import, not per row
    cache = db.info.setdefault("import_client_language", {})
    key = (scope.business_id, user.id)
    if key not in cache:
        cache[key] = default_client_language(db, scope.business_id, user)
    return cache[key]


def _phone_language(db: Session, scope: ImportScope, data: dict[str, Any]) -> Optional[str]:
    # a foreign number speaks for itself (client_language.phone_language); the time zone once per import
    cache = db.info.setdefault("import_salon_timezone", {})
    if scope.business_id not in cache:
        cache[scope.business_id] = salon_timezone(db, scope.business_id)
    return phone_language(data.get("phone"), cache[scope.business_id])


def _create_client(
    db: Session,
    scope: ImportScope,
    user: User,
    data: dict[str, Any],
) -> Client:
    client = Client(
        owner_id=user.id if scope.business_id is None else None,
        full_name=data["full_name"],
        birth_date=date.fromisoformat(data["birth_date"]) if data.get("birth_date") else None,
        gender=data.get("gender"),
        contact_phone=data.get("phone"),
        contact_email=data.get("email"),
        language=data.get("language") or _phone_language(db, scope, data) or _default_language(db, scope, user),
    )
    db.add(client)
    db.flush()
    _save_contacts(db, client, data)
    _ensure_relations(db, scope, user, client.id)
    return client


def _save_client_note(db: Session, scope: ImportScope, user: User, client_id: int, body: Optional[str]) -> None:
    """The file's comment as a note on the card, once: importing the same file again adds no copy.

    Notes belong to a salon, so a solo specialist's import (no business) keeps none.
    """
    if not body or scope.business_id is None:
        return
    exists = (
        db.query(ClientNote.id)
        .filter(ClientNote.client_id == client_id, ClientNote.business_id == scope.business_id,
                ClientNote.body == body)
        .first()
    )
    if exists is None:
        db.add(ClientNote(client_id=client_id, business_id=scope.business_id, author_id=user.id, body=body))


def _save_tags(db: Session, scope: ImportScope, client_id: int, tags: Optional[list[str]]) -> None:
    """The file's tags added to the card's in this salon; the card keeps its own and its spelling.

    Tags belong to the salon's card, so a solo specialist's import (no business) keeps none.
    """
    if not tags or scope.business_id is None:
        return
    relation = (
        db.query(ClientBusinessRelation)
        .filter(ClientBusinessRelation.client_id == client_id,
                ClientBusinessRelation.business_id == scope.business_id)
        .first()
    )
    if relation is None:
        return
    current = client_tags_core.card_tags(relation)
    merged = client_tags_core.edited(current, tags)
    if len(merged) > MAX_TAGS:
        raise ImportRowError("too_many_tags", "client_tags")
    if merged != current:
        relation.tags = merged


def _save_field_values(db: Session, scope: ImportScope, client_id: int, values: Optional[dict[str, Any]]) -> None:
    """Values checked at preview; a field archived since then is skipped, a changed one checked again."""
    if not values or scope.business_id is None:
        return
    fields = active_client_fields(db, scope.business_id)
    for key, value in values.items():
        field_row = fields.get(int(key)) if str(key).isdigit() else None
        if field_row is None:
            continue
        try:
            cleaned = client_fields_core.clean_value(field_row, value)
        except client_fields_core.FieldValueError as exc:
            raise ImportRowError("invalid_field", f"{FIELD_TARGET_PREFIX}{key}") from exc
        stored = db.query(ClientFieldValue).filter(ClientFieldValue.field_id == field_row.id,
                                                   ClientFieldValue.client_id == client_id).first()
        if stored is None:
            db.add(ClientFieldValue(field_id=field_row.id, client_id=client_id, value=cleaned))
        else:
            stored.value = cleaned


def _save_contacts(db: Session, client: Client, data: dict[str, Any]) -> None:
    client_contacts.sync_from_columns(db, client)
    if data.get("extra_phones"):
        client_contacts.add_contacts(db, client, "phone", data["extra_phones"])


def _client_keys(client: Client) -> tuple[set[str], set[str]]:
    phones = {normalize_phone(c.value) for c in client.contacts if c.kind == "phone"}
    emails = {normalize_email(c.value) for c in client.contacts if c.kind == "email"}
    return phones - {None}, emails - {None}


def _resolve_service_for_row(
    db: Session,
    lookups: Lookups,
    data: dict[str, Any],
    scope: ImportScope,
    user: User,
) -> tuple[Optional[Service], Optional[tuple[str, int]]]:
    service_id = data.get("service_id")
    if service_id:
        service = db.get(Service, service_id)
        if service is None or service.deleted_at is not None:
            raise ImportRowError("unknown_service", "visit_service")
        if scope.business_id is not None and service.business_id != scope.business_id:
            raise ImportRowError("unknown_service", "visit_service")
        if scope.business_id is None and service.specialist_id != user.id:
            raise ImportRowError("unknown_service", "visit_service")
        return service, None
    name = (data.get("service_name") or "").strip()
    if not name:
        return None, None
    ids = lookups.service_ids_by_name.get(_normalize_name(name), [])
    if len(set(ids)) > 1:
        raise ImportRowError("ambiguous_service", "visit_service")
    if ids:
        service = db.get(Service, ids[0])
        if service is not None:
            return service, None
    if not data.get("creates_service"):
        raise ImportRowError("unknown_service", "visit_service")
    service = Service(
        specialist_id=user.id,
        business_id=scope.business_id,
        name=name[:255],
        duration_minutes=int(data.get("duration_minutes") or DEFAULT_DURATION_MINUTES),
        price=data.get("price"),
        is_active=True,
    )
    db.add(service)
    db.flush()
    return service, (_normalize_name(name), service.id)


def _resolve_item_services(
    db: Session,
    lookups: Lookups,
    items: list[dict[str, Any]],
    scope: ImportScope,
    user: User,
) -> tuple[list[Optional[Service]], list[tuple[str, int]]]:
    """The services of a several-service row; a new name is created once even if the row repeats it."""
    services: list[Optional[Service]] = []
    created: list[tuple[str, int]] = []
    made_here: dict[str, Service] = {}
    for item in items:
        key = _normalize_name(item.get("service_name") or "")
        if not item.get("service_id") and key in made_here:
            services.append(made_here[key])
            continue
        service, new = _resolve_service_for_row(db, lookups, item, scope, user)
        if new is not None and service is not None:
            made_here[new[0]] = service
            created.append(new)
        services.append(service)
    return services, created


@dataclass
class RowOutcome:
    action: str
    client_id: Optional[int]
    old_phone: Optional[str] = None
    old_email: Optional[str] = None
    new_phone: Optional[str] = None
    new_email: Optional[str] = None
    created_services: list[tuple[str, int]] = field(default_factory=list)
    # all keys the card ends up with; None means "just the primary pair above"
    phone_keys: Optional[set[str]] = None
    email_keys: Optional[set[str]] = None


def _forget_contact(values: dict[str, set[int]], key: Optional[str], client_id: int) -> None:
    if not key:
        return
    current = values.get(key)
    if current is None:
        return
    current.discard(client_id)
    if not current:
        values.pop(key, None)


def _client_visit_starts(db: Session, scope: ImportScope, lookups: Lookups, client_id: int) -> dict[str, Optional[int]]:
    """The client's visits in this salon (a solo specialist's: outside any salon) by start.

    A client the preview has not created yet (negative stand-in id) has none.
    """
    if client_id not in lookups.visit_starts:
        starts: dict[str, Optional[int]] = {}
        if client_id > 0:
            business = (Visit.business_id == scope.business_id if scope.business_id is not None
                        else Visit.business_id.is_(None))
            for visit_id, start in (db.query(Visit.id, Visit.date_start)
                                    .filter(Visit.client_id == client_id, business, Visit.deleted_at.is_(None))
                                    .order_by(Visit.id)):
                starts.setdefault(start.isoformat(), visit_id)
        lookups.visit_starts[client_id] = starts
    return lookups.visit_starts[client_id]


def apply_row_outcome(lookups: Lookups, outcome: RowOutcome) -> None:
    if outcome.client_id is None:
        return
    if outcome.action == "update":
        _forget_contact(lookups.client_ids_by_phone, normalize_phone(outcome.old_phone), outcome.client_id)
        _forget_contact(lookups.client_ids_by_email, normalize_email(outcome.old_email), outcome.client_id)
    if outcome.action in ("update", "create"):
        new_phone = normalize_phone(outcome.new_phone)
        if new_phone:
            lookups.client_ids_by_phone.setdefault(new_phone, set()).add(outcome.client_id)
        new_email = normalize_email(outcome.new_email)
        if new_email:
            lookups.client_ids_by_email.setdefault(new_email, set()).add(outcome.client_id)
        lookups.client_contacts[outcome.client_id] = (outcome.new_phone, outcome.new_email)
        if outcome.phone_keys is not None or outcome.email_keys is not None:
            _index_client(lookups, outcome.client_id, outcome.phone_keys or set(), outcome.email_keys or set())
    for name, service_id in outcome.created_services:
        lookups.service_ids_by_name.setdefault(name, []).append(service_id)


def _execute_row(
    db: Session,
    batch: ImportBatch,
    scope: ImportScope,
    user: User,
    row: ImportRow,
    lookups: Lookups,
) -> RowOutcome:
    client_data = row.client_data or {}
    phone = client_data.get("phone")
    email = client_data.get("email")
    extra_phones = client_data.get("extra_phones") or []
    match_id = match_client(lookups, phone, email, extra_phones)
    policy = batch.duplicate_policy
    action = decide_action(match_id, policy)

    if action == "skip" and match_id is not None:
        row.client_id = match_id
        row.action = "skip"
        row.status = "skipped"
        row.processed_at = utcnow()
        return RowOutcome(action="skip", client_id=match_id)

    if action == "update" and match_id is not None:
        ensure_no_contact_conflict(lookups, phone, email, match_id, extra_phones)
        client = db.get(Client, match_id)
        if client is None or client.deleted_at is not None:
            raise ImportRowError("client_missing")
        old_phone = client.contact_phone
        old_email = client.contact_email
        _apply_client_values(client, client_data)
        _save_contacts(db, client, client_data)
        _ensure_relations(db, scope, user, client.id)
        row.client_id = client.id
        row.action = "update"
        outcome = RowOutcome(
            action="update",
            client_id=client.id,
            old_phone=old_phone,
            old_email=old_email,
            new_phone=client.contact_phone,
            new_email=client.contact_email,
        )
    else:
        client = _create_client(db, scope, user, client_data)
        row.client_id = client.id
        row.action = "create"
        outcome = RowOutcome(
            action="create",
            client_id=client.id,
            new_phone=client.contact_phone,
            new_email=client.contact_email,
        )
    outcome.phone_keys, outcome.email_keys = _client_keys(client)
    _save_field_values(db, scope, client.id, client_data.get("fields"))
    _save_client_note(db, scope, user, client.id, client_data.get("note"))
    _save_tags(db, scope, client.id, client_data.get("tags"))

    visit_data = row.visit_data
    starts = _client_visit_starts(db, scope, lookups, client.id) if visit_data and not row.visit_id else {}
    known = starts.get(visit_data["date_start"]) if visit_data and not row.visit_id else None
    if known is not None:
        # loaded before (an overlapping export or a row above): the row points at that visit
        row.visit_id = known
        row.visit_data = {**visit_data, "exists": True}
    elif visit_data and not row.visit_id:
        specialist_id = int(visit_data.get("specialist_id") or user.id)
        start = datetime.fromisoformat(visit_data["date_start"])
        items = visit_data.get("items") or []
        if items:
            services, outcome.created_services = _resolve_item_services(db, lookups, items, scope, user)
            lines = _item_lines(items, services, specialist_id, visit_data.get("file_minutes"),
                                bool(visit_data.get("price_from_file")))
            service = services[0]
            duration = visit_chain.total_minutes(lines)
            if visit_data.get("price_from_file"):
                price = visit_data.get("price")
            else:
                known = visit_chain.total_price(lines)
                price = float(known) if known is not None else None
            names = [line.service_name for line in lines if line.service_name]
            service_name = " + ".join(names) if names else None
        else:
            service, created_service = _resolve_service_for_row(db, lookups, visit_data, scope, user)
            services = [service] if service is not None else []
            outcome.created_services = [created_service] if created_service else []
            lines = []
            duration = int(visit_data.get("duration_minutes") or DEFAULT_DURATION_MINUTES)
            # the file's own duration wins; otherwise the service's (it may have come in a row above)
            if not visit_data.get("file_minutes") and service is not None and service.duration_minutes:
                duration = service.duration_minutes
            price = visit_data.get("price")
            service_name = service.name if service is not None else visit_data.get("service_name")
        from app.api.core.crm_metering import enforce_visit_quota
        from app.api.core import visit_currency
        enforce_visit_quota(db, scope.business_id, specialist_id, start, visit_data.get("status") or "completed")
        # The preview showed prices in the business currency, so the visit keeps that unit.
        # Same rule as a visit made by hand: solo and foreign catalog stay unknown.
        currency = visit_currency.currency_for_catalog(
            visit_currency.lock_business_currency(db, scope.business_id),
            scope.business_id,
            [item for item in services if item is not None],
        )
        visit = Visit(
            client_id=client.id,
            specialist_id=specialist_id,
            service_id=service.id if service is not None else None,
            business_id=scope.business_id,
            currency_snapshot=currency,
            source="import",
            date_start=start,
            date_end=start + timedelta(minutes=duration),
            service_name=service_name,
            price=price,
            status=visit_data.get("status") or "completed",
            payment_method=visit_data.get("payment_method"),
            note=visit_data.get("note"),
            created_at=utcnow(),
        )
        # history: the items are laid out as the file says, without clash or room checks
        visit.items = visit_chain.build_items(start, lines)
        db.add(visit)
        db.flush()
        row.visit_id = visit.id
        starts[visit_data["date_start"]] = visit.id
        if visit_data.get("exists"):
            row.visit_data = {**visit_data, "exists": False}

    row.status = "imported"
    row.processed_at = utcnow()
    return outcome


def _refresh_batch_counts(db: Session, batch: ImportBatch) -> None:
    actions: dict[str, int] = {}
    rows = (
        db.query(ImportRow.status, ImportRow.action, func.count(ImportRow.id))
        .filter(ImportRow.batch_id == batch.id)
        .group_by(ImportRow.status, ImportRow.action)
        .all()
    )
    errors = 0
    for status_value, action_value, amount in rows:
        if status_value in ("imported", "skipped") and action_value:
            actions[action_value] = actions.get(action_value, 0) + amount
        if status_value in ("error", "failed"):
            errors += amount
    batch.created_count = actions.get("create", 0)
    batch.updated_count = actions.get("update", 0)
    batch.skipped_count = actions.get("skip", 0)
    batch.error_count = errors
    batch.valid_count = max(0, batch.row_count - errors)
    batch.updated_at = utcnow()


def execute_batch(
    db: Session,
    batch: ImportBatch,
    scope: ImportScope,
    user: User,
    *,
    expected: Optional[tuple] = None,
) -> bool:
    """Execute only the exact preview the owner approved, under the shared batch lock."""
    with _batch_lock(db, batch):
        actual = (batch.source_hash, batch.mapping_version, batch.preview_version, batch.duplicate_policy)
        if expected is not None and actual != expected:
            raise ImportFileError("import_preview_outdated", status_code=409)
        if batch.status in ("completed", "completed_with_errors"):
            return False
        if batch.status not in ("previewed", "importing", "failed") or not batch.preview_version:
            raise ImportFileError("import_preview_required", status_code=409)
        if (batch.status == "previewed" and batch.preview_currency
                and scope.business_id and batch.preview_currency != scope.currency):
            # R27: the preview priced the visits in another currency; nothing is written yet
            raise ImportFileError("import_currency_changed", status_code=409)
        return _execute_batch_locked(db, batch, scope, user)


def _execute_batch_locked(
    db: Session,
    batch: ImportBatch,
    scope: ImportScope,
    user: User,
) -> bool:
    batch.status = "importing"
    batch.confirmed_at = batch.confirmed_at or utcnow()
    if (
        batch.source_blob is not None
        and batch.source_expires_at is not None
        and batch.source_expires_at <= utcnow()
    ):
        _clear_source(db, batch)
    batch.updated_at = utcnow()
    db.commit()

    lookups = load_lookups(db, scope, user)
    pending = (
        db.query(ImportRow)
        .filter(ImportRow.batch_id == batch.id, ImportRow.status == "valid")
        .order_by(ImportRow.row_number)
        .all()
    )
    for queued in pending:
        row_id = queued.id
        try:
            row = db.get(ImportRow, row_id)
            if row is None or row.status != "valid":
                continue
            outcome = _execute_row(db, batch, scope, user, row, lookups)
            batch.last_checkpoint = row.row_number
            _refresh_batch_counts(db, batch)
            db.commit()
            apply_row_outcome(lookups, outcome)
        except ImportRowError as exc:
            db.rollback()
            row = db.get(ImportRow, row_id)
            batch = db.get(ImportBatch, batch.id)
            if row is not None:
                row.status = "failed"
                row.error_code = exc.code
                row.error_detail = exc.detail
                row.processed_at = utcnow()
                batch.last_checkpoint = row.row_number
            _refresh_batch_counts(db, batch)
            db.commit()
            lookups = load_lookups(db, scope, user)
        except Exception:
            db.rollback()
            logger.exception("import: row %s of batch %s failed", row_id, batch.id)
            row = db.get(ImportRow, row_id)
            batch = db.get(ImportBatch, batch.id)
            if row is not None:
                row.status = "failed"
                row.error_code = "row_failed"
                row.error_detail = None
                row.processed_at = utcnow()
                batch.last_checkpoint = row.row_number
            _refresh_batch_counts(db, batch)
            db.commit()
            lookups = load_lookups(db, scope, user)

    remaining = (
        db.query(func.count(ImportRow.id))
        .filter(ImportRow.batch_id == batch.id, ImportRow.status == "valid")
        .scalar()
        or 0
    )
    _refresh_batch_counts(db, batch)
    if remaining == 0:
        batch.status = "completed_with_errors" if batch.error_count else "completed"
        batch.finished_at = utcnow()
        _clear_source(db, batch)
    batch.updated_at = utcnow()
    db.commit()
    db.refresh(batch)
    return True


def batch_payload(db: Session, scope: ImportScope, batch: ImportBatch) -> dict[str, Any]:
    failed = (
        db.query(func.count(ImportRow.id))
        .filter(ImportRow.batch_id == batch.id, ImportRow.status == "failed")
        .scalar()
        or 0
    )
    return {
        "id": batch.id,
        "status": batch.status,
        "source_filename": batch.source_filename,
        "source_hash": batch.source_hash,
        "content_type": batch.content_type,
        "headers": batch.headers or [],
        "column_signature": batch.column_signature,
        "mapping": batch.mapping,
        "suggested_mapping": suggested_mapping(db, scope, batch),
        "mapping_version": batch.mapping_version,
        "preview_version": batch.preview_version,
        "duplicate_policy": batch.duplicate_policy or "skip",
        "row_count": batch.row_count,
        "valid_count": batch.valid_count,
        "error_count": batch.error_count,
        "create_count": batch.create_count,
        "update_count": batch.update_count,
        "skip_count": batch.skip_count,
        "created_count": batch.created_count,
        "updated_count": batch.updated_count,
        "skipped_count": batch.skipped_count,
        "failed_count": failed,
        "last_checkpoint": batch.last_checkpoint,
        "timezone": scope.timezone,
        "currency": scope.currency,
        "preview_currency": batch.preview_currency,
        "created_at": batch.created_at,
        "updated_at": batch.updated_at,
        "previewed_at": batch.previewed_at,
        "confirmed_at": batch.confirmed_at,
        "finished_at": batch.finished_at,
        "source_expires_at": batch.source_expires_at,
    }


def row_payload(row: ImportRow) -> dict[str, Any]:
    return {
        "row_number": row.row_number,
        "status": row.status,
        "action": row.action,
        "error_code": row.error_code,
        "error_detail": row.error_detail,
        "client_id": row.client_id,
        "visit_id": row.visit_id,
        "client": row.client_data,
        "visit": row.visit_data,
    }
