"""Import of the salon's catalogues (R8): services and products from CSV or XLSX.

One call reads the file, maps its columns by their names (en/ru/cs/pl/de), checks every row and says what it would
do: create, update or leave unchanged. With apply the good rows are written in one transaction; rows with errors
are skipped and reported. A row is matched by its name within the salon, so the same file imported again changes
nothing. Columns missing from the file leave the stored values alone.
"""
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Optional

from sqlalchemy.orm import Session

from app.api.core import import_service
from app.api.core.import_service import ImportFileError, ImportScope, _normalize_header
from app.db.models.product import Product
from app.db.models.service import Service
from app.db.models.service_specialist import ServiceSpecialist
from app.db.models.user import User

MAX_PRICE = Decimal(100_000_000)
_PARENS = re.compile(r"\s*\(.*?\)\s*")


class RowError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _text(value: Optional[str], limit: int) -> Optional[str]:
    value = (value or "").strip()
    if len(value) > limit:
        raise RowError("text_too_long")
    return value or None


def _money(code: str) -> Callable[[Optional[str]], Optional[Decimal]]:
    def parse(value: Optional[str]) -> Optional[Decimal]:
        text = (value or "").replace(" ", "").replace(" ", "").replace(",", ".")
        if not text:
            return None
        if not re.fullmatch(r"\d+(?:\.\d{1,2})?", text):
            raise RowError(code)
        amount = Decimal(text)
        if amount > MAX_PRICE:
            raise RowError(code)
        return amount
    return parse


def _number(code: str, *, whole: bool = False, positive: bool = False, upper: float = 1_000_000_000):
    def parse(value: Optional[str]):
        text = (value or "").replace(" ", "").replace(" ", "").replace(",", ".")
        if not text:
            return None
        try:
            number = Decimal(text)
        except InvalidOperation:
            raise RowError(code) from None
        if not number.is_finite() or number < 0 or (positive and number == 0) or number > upper:
            raise RowError(code)
        if whole:
            if number != number.to_integral_value():
                raise RowError(code)
            return int(number)
        return float(number)
    return parse


@dataclass(frozen=True)
class Column:
    target: str
    names: tuple[str, ...]
    parse: Callable[[Optional[str]], Any]


@dataclass(frozen=True)
class Kind:
    columns: tuple[Column, ...]
    needs_business: bool = False


def _names(*names: str) -> tuple[str, ...]:
    return tuple(_normalize_header(name) for name in names)


NAME = Column("name", _names("name", "title", "service", "product", "název", "nazev", "služba", "zboží", "produkt",
                             "название", "наименование", "услуга", "товар", "nazwa", "usługa", "bezeichnung",
                             "dienstleistung", "artikel"), lambda value: _text(value, 200))
CATEGORY = Column("category", _names("category", "kategorie", "категория", "kategoria", "kategorie"),
                  lambda value: _text(value, 100))
DESCRIPTION = Column("description", _names("description", "popis", "описание", "opis", "beschreibung"),
                     lambda value: _text(value, 2000))

KINDS: dict[str, Kind] = {
    "services": Kind((
        NAME,
        Column("price", _names("price", "cena", "цена", "стоимость", "preis"), _money("price_invalid")),
        Column("duration_minutes", _names("duration", "minutes", "délka", "trvání", "длительность", "минуты",
                                          "czas", "czas trwania", "dauer", "minuten"),
               _number("duration_invalid", whole=True, positive=True, upper=24 * 60)),
        CATEGORY,
        DESCRIPTION,
    )),
    "products": Kind((
        NAME,
        Column("unit", _names("unit", "jednotka", "единица", "ед. изм.", "jednostka", "einheit"),
               lambda value: _text(value, 20)),
        Column("price_per_unit", _names("price", "price per unit", "cena", "cena za jednotku", "цена",
                                        "цена за единицу", "cena jednostkowa", "preis", "stückpreis"),
               _money("price_invalid")),
        Column("quantity", _names("quantity", "stock", "množství", "zásoba", "количество", "остаток", "ilość",
                                  "stan", "menge", "bestand"), _number("quantity_invalid")),
        Column("min_quantity", _names("minimum", "min quantity", "minimální zásoba", "минимум", "минимальный остаток",
                                      "minimalny stan", "mindestbestand"), _number("quantity_invalid")),
        Column("barcode", _names("barcode", "ean", "čárový kód", "штрихкод", "kod kreskowy", "strichcode"),
               lambda value: _text(value, 64)),
        Column("supplier", _names("supplier", "dodavatel", "поставщик", "dostawca", "lieferant"),
               lambda value: _text(value, 200)),
        CATEGORY,
        DESCRIPTION,
    ), needs_business=True),
}

# what a re-import may change; stock is moved by receipts and sales, so a product's quantity is only set on create
UPDATABLE = {
    "services": ("price", "duration_minutes", "category", "description"),
    "products": ("unit", "price_per_unit", "min_quantity", "barcode", "supplier", "category", "description"),
}


@dataclass
class RowResult:
    row_number: int
    key: Optional[str]
    action: str
    errors: list[str] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    existing: Any = None


def map_columns(kind: Kind, headers: list[str]) -> dict[str, int]:
    """target -> column index, by the header's name; the first matching column wins."""
    found: dict[str, int] = {}
    for index, header in enumerate(headers):
        plain = _normalize_header(_PARENS.sub(" ", header or ""))
        for column in kind.columns:
            if column.target not in found and plain in column.names:
                found[column.target] = index
                break
    return found


def _existing(db: Session, scope: ImportScope, user: User, kind_name: str) -> dict[str, Any]:
    if kind_name == "services":
        query = db.query(Service).filter(Service.deleted_at.is_(None))
        query = (query.filter(Service.business_id == scope.business_id) if scope.business_id
                 else query.filter(Service.business_id.is_(None), Service.specialist_id == user.id))
    else:
        query = db.query(Product).filter(Product.business_id == scope.business_id)
    rows: dict[str, Any] = {}
    for row in query.order_by(Service.id if kind_name == "services" else Product.id).all():
        rows.setdefault(_key(row.name), row)
    return rows


def _key(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip()).casefold()


def _same(stored: Any, new: Any) -> bool:
    if stored is None or new is None:
        return stored is new
    if isinstance(new, (Decimal, float, int)) and not isinstance(new, bool):
        return Decimal(str(stored)) == Decimal(str(new))
    return stored == new


def read(db: Session, scope: ImportScope, user: User, kind_name: str, content: bytes,
         filename: Optional[str]) -> tuple[dict[str, str], list[RowResult]]:
    kind = KINDS[kind_name]
    if kind.needs_business and not scope.business_id:
        raise ImportFileError("business_required", status_code=403)
    headers, parsed, _ = import_service.parse_file(content, filename)
    columns = map_columns(kind, headers)
    if "name" not in columns:
        raise ImportFileError("catalog_import_name_column")
    existing = _existing(db, scope, user, kind_name)
    seen: set[str] = set()
    results = []
    for source in parsed:
        result = RowResult(row_number=source.row_number, key=None, action="error")
        if source.error_code:
            result.errors.append(source.error_code)
            results.append(result)
            continue
        for column in kind.columns:
            if column.target not in columns:
                continue
            index = columns[column.target]
            raw = source.values[index] if index < len(source.values) else None
            try:
                result.values[column.target] = column.parse(raw)
            except RowError as exc:
                result.errors.append(exc.code)
        name = result.values.get("name")
        if not name:
            if "name_required" not in result.errors:
                result.errors.insert(0, "name_required")
        else:
            result.key = name.strip()
            key = _key(name)
            if key in seen:
                result.errors.append("duplicate_in_file")
            seen.add(key)
            result.existing = existing.get(key)
        if not result.errors:
            if result.existing is None:
                result.action = "create"
            elif any(field in result.values and not _same(getattr(result.existing, field), result.values[field])
                     for field in UPDATABLE[kind_name]):
                result.action = "update"
            else:
                result.action = "unchanged"
        results.append(result)
    mapped = {target: headers[index] for target, index in sorted(columns.items(), key=lambda item: item[1])}
    return mapped, results


def apply(db: Session, scope: ImportScope, user: User, kind_name: str, results: list[RowResult]) -> None:
    for result in results:
        if result.action == "update":
            for field_name in UPDATABLE[kind_name]:
                if field_name in result.values:
                    setattr(result.existing, field_name, result.values[field_name])
        elif result.action == "create":
            values = {k: v for k, v in result.values.items() if v is not None}
            values["name"] = result.key
            if kind_name == "services":
                service = Service(specialist_id=user.id, business_id=scope.business_id, is_active=True, **values)
                db.add(service)
                db.flush()
                # the importing owner provides it, as with a service made by hand
                db.add(ServiceSpecialist(service_id=service.id, specialist_id=user.id))
            else:
                values.setdefault("unit", "pcs")
                db.add(Product(business_id=scope.business_id, currency=(scope.currency or "EUR").upper(),
                               is_active=True, **values))
    db.commit()
