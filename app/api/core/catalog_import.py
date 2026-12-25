"""Import of the salon's catalogues (R8): services, products, staff and loyalty balances from CSV or XLSX.

One call reads the file, maps its columns by their names (en/ru/cs/pl/de), checks every row and says what it would
do: create, update or leave unchanged. With apply the good rows are written; rows with errors are skipped and
reported. Services and products match by name within the salon, staff by e-mail or phone, balances by the client's
phone or e-mail - so the same file imported again changes nothing. Columns missing from the file leave the stored
values alone.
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


def _email(value: Optional[str]) -> Optional[str]:
    text = (value or "").strip().lower()
    if not text:
        return None
    if len(text) > 255 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", text):
        raise RowError("email_invalid")
    return text


def _phone(value: Optional[str]) -> Optional[str]:
    text = (value or "").strip()
    if not text:
        return None
    digits = re.sub(r"\D", "", text)
    if not 6 <= len(digits) <= 15:
        raise RowError("phone_invalid")
    return ("+" if text.startswith("+") or text.startswith("00") else "") + (digits[2:] if text.startswith("00") else digits)


def _percent(value: Optional[str]) -> Optional[Decimal]:
    number = _number("commission_invalid", upper=100)(value)
    return None if number is None else Decimal(str(number))


def _currency(value: Optional[str]) -> Optional[str]:
    text = (value or "").strip().upper()
    if not text:
        return None
    if not re.fullmatch(r"[A-Z]{3}", text):
        raise RowError("currency_invalid")
    return text


@dataclass(frozen=True)
class Column:
    target: str
    names: tuple[str, ...]
    parse: Callable[[Optional[str]], Any]


@dataclass(frozen=True)
class Kind:
    columns: tuple[Column, ...]
    needs_business: bool = False
    required: tuple[str, ...] = ("name",)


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
        Column("purchase_price", _names("purchase price", "cost", "nákupní cena", "nakupni cena", "закупочная цена",
                                        "себестоимость", "cena zakupu", "einkaufspreis"), _money("price_invalid")),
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
    "employees": Kind((
        Column("name", _names("name", "full name", "jméno", "jméno a příjmení", "имя", "фио", "imię i nazwisko",
                              "imie i nazwisko", "name", "vollständiger name"), lambda value: _text(value, 255)),
        Column("email", _names("email", "e-mail", "почта", "электронная почта", "mail"), lambda value: _email(value)),
        Column("phone", _names("phone", "telefon", "телефон", "mobile", "mobil", "handy"), lambda value: _phone(value)),
        Column("position", _names("position", "pozice", "role", "должность", "stanowisko", "funktion"),
               lambda value: _text(value, 100)),
        Column("commission_percentage", _names("commission", "commission %", "provize", "процент", "комиссия",
                                               "prowizja", "provision"), _percent),
    ), needs_business=True),
    "balances": Kind((
        Column("name", _names("name", "client", "klient", "клиент", "имя", "фио", "klientka", "kunde"),
               lambda value: _text(value, 255)),
        Column("email", _names("email", "e-mail", "почта", "mail"), lambda value: _email(value)),
        Column("phone", _names("phone", "telefon", "телефон", "mobile", "mobil", "handy"), lambda value: _phone(value)),
        Column("points", _names("points", "body", "баллы", "punkty", "punkte"), _number("points_invalid")),
        Column("cashback", _names("cashback", "bonus", "bonuses", "бонусы", "кешбэк", "кэшбэк", "bonusy",
                                  "premia", "guthaben"), _money("cashback_invalid")),
        Column("currency", _names("currency", "měna", "валюта", "waluta", "währung"), lambda value: _currency(value)),
    ), needs_business=True, required=()),
}

# what a re-import may change; stock is moved by receipts and sales, so a product's quantity is only set on create
UPDATABLE = {
    "services": ("price", "duration_minutes", "category", "description"),
    "products": ("unit", "price_per_unit", "purchase_price", "min_quantity", "barcode", "supplier", "category", "description"),
    # pay terms of people already hired are changed in their card, not by a file
    "employees": (),
    "balances": (),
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


def _key(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip()).casefold()


def _same(stored: Any, new: Any) -> bool:
    if stored is None or new is None:
        return stored is new
    if isinstance(new, (Decimal, float, int)) and not isinstance(new, bool):
        return Decimal(str(stored)) == Decimal(str(new))
    return stored == new


# --- services and products: by name within the salon ----------------------------------------------------------
def _named(db: Session, scope: ImportScope, user: User, kind_name: str) -> dict[str, Any]:
    if kind_name == "services":
        query = db.query(Service).filter(Service.deleted_at.is_(None))
        query = (query.filter(Service.business_id == scope.business_id) if scope.business_id
                 else query.filter(Service.business_id.is_(None), Service.specialist_id == user.id))
        query = query.order_by(Service.id)
    else:
        query = db.query(Product).filter(Product.business_id == scope.business_id).order_by(Product.id)
    rows: dict[str, Any] = {}
    for row in query.all():
        rows.setdefault(_key(row.name), row)
    return rows


def _decide_named(result: "RowResult", kind_name: str, existing: dict[str, Any], seen: set[str]) -> None:
    name = result.values.get("name")
    if not name:
        result.errors.insert(0, "name_required")
        return
    result.key = name.strip()
    key = _key(name)
    if key in seen:
        result.errors.append("duplicate_in_file")
    seen.add(key)
    result.existing = existing.get(key)
    if result.errors:
        return
    if result.existing is None:
        result.action = "create"
    elif any(field_name in result.values and not _same(getattr(result.existing, field_name), result.values[field_name])
             for field_name in UPDATABLE[kind_name]):
        result.action = "update"
    else:
        result.action = "unchanged"


# --- staff: by e-mail or phone -------------------------------------------------------------------------------
def _salon_staff_user_ids(db: Session, scope: ImportScope) -> set[int]:
    from app.api.core.permissions import salon_staff_clause
    from app.db.models.employee import Employee
    return {row[0] for row in db.query(Employee.employee_user_id).filter(salon_staff_clause(scope.business_id)).all()}


def _user_by_contact(db: Session, email: Optional[str], phone: Optional[str]) -> Optional[User]:
    from sqlalchemy import func
    if email:
        found = db.query(User).filter(func.lower(User.email) == email).first()
        if found:
            return found
    if phone:
        return db.query(User).filter(User.phone == phone).first()
    return None


def _decide_employee(db: Session, scope: ImportScope, result: "RowResult", staff_ids: set[int], seen: set[str]) -> None:
    values = result.values
    if not values.get("name"):
        result.errors.insert(0, "name_required")
    if not values.get("email") and not values.get("phone") and "email_invalid" not in result.errors \
            and "phone_invalid" not in result.errors:
        result.errors.append("email_or_phone_required")
    if result.errors:
        result.key = values.get("name")
        return
    result.key = values["name"]
    keys = {k for k in (values.get("email"), values.get("phone")) if k}
    if keys & seen:
        result.errors.append("duplicate_in_file")
        return
    seen.update(keys)
    user = _user_by_contact(db, values.get("email"), values.get("phone"))
    if user is None:
        result.action = "create"
    elif user.id in staff_ids:
        result.existing = user
        result.action = "unchanged"
    else:
        # somebody else's account - never attached to this salon by a file
        result.errors.append("user_exists")


# --- loyalty balances: the client's points and cashback per currency are set to the file's values ------------------
def _decide_balance(db: Session, scope: ImportScope, result: "RowResult", seen: set[int]) -> None:
    from app.api.core import cashback_wallets
    from app.api.core.permissions import get_business_client_ids
    from app.db.models.client import Client
    from app.db.models.client_business_relation import ClientBusinessRelation
    values = result.values
    result.key = values.get("name") or values.get("email") or values.get("phone")
    if values.get("points") is None and values.get("cashback") is None and not result.errors:
        result.errors.append("balance_required")
    if not values.get("email") and not values.get("phone"):
        if "email_invalid" not in result.errors and "phone_invalid" not in result.errors:
            result.errors.append("email_or_phone_required")
    if result.errors:
        return
    salon = get_business_client_ids(db, scope.business_id) or set()
    matches: set[int] = set()
    if values.get("phone"):
        digits = re.sub(r"\D", "", values["phone"])
        candidates = db.query(Client.id, Client.contact_phone).filter(Client.id.in_(salon), Client.deleted_at.is_(None),
                                                                     Client.contact_phone.isnot(None)).all()
        matches |= {cid for cid, phone in candidates if re.sub(r"\D", "", phone or "")[-9:] == digits[-9:]}
    if not matches and values.get("email"):
        from sqlalchemy import func
        matches |= {row[0] for row in db.query(Client.id).filter(
            Client.id.in_(salon), Client.deleted_at.is_(None), func.lower(Client.contact_email) == values["email"]).all()}
    if not matches:
        result.errors.append("client_not_found")
        return
    if len(matches) > 1:
        result.errors.append("client_ambiguous")
        return
    client_id = matches.pop()
    if client_id in seen:
        result.errors.append("duplicate_in_file")
        return
    seen.add(client_id)
    currency = values.get("currency") or (scope.currency or "EUR").upper()
    relation = db.query(ClientBusinessRelation).filter_by(client_id=client_id, business_id=scope.business_id).first()
    points_now = Decimal(str(relation.loyalty_points or 0)) if relation else Decimal(0)
    cash_now = cashback_wallets.known_balance(db, client_id, scope.business_id, currency)
    points_delta = Decimal(str(values["points"])) - points_now if values.get("points") is not None else Decimal(0)
    cash_delta = values["cashback"] - cash_now if values.get("cashback") is not None else Decimal(0)
    result.existing = {"client_id": client_id, "currency": currency, "points": points_delta, "cashback": cash_delta}
    result.action = "update" if points_delta or cash_delta else "unchanged"


def read(db: Session, scope: ImportScope, user: User, kind_name: str, content: bytes,
         filename: Optional[str]) -> tuple[dict[str, str], list[RowResult]]:
    kind = KINDS[kind_name]
    if kind.needs_business and not scope.business_id:
        raise ImportFileError("business_required", status_code=403)
    if kind_name == "employees" and user.role not in ("admin", "business_owner"):
        raise ImportFileError("not_allowed", status_code=403)
    headers, parsed, _ = import_service.parse_file(content, filename)
    columns = map_columns(kind, headers)
    if "name" in kind.required and "name" not in columns:
        raise ImportFileError("catalog_import_name_column")
    if kind_name in ("employees", "balances") and not {"email", "phone"} & set(columns):
        raise ImportFileError("catalog_import_contact_column")
    named = _named(db, scope, user, kind_name) if kind_name in ("services", "products") else {}
    staff_ids = _salon_staff_user_ids(db, scope) if kind_name == "employees" else set()
    seen: set = set()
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
        if kind_name == "employees":
            _decide_employee(db, scope, result, staff_ids, seen)
        elif kind_name == "balances":
            _decide_balance(db, scope, result, seen)
        else:
            _decide_named(result, kind_name, named, seen)
        if result.errors:
            result.action = "error"
        results.append(result)
    mapped = {target: headers[index] for target, index in sorted(columns.items(), key=lambda item: item[1])}
    return mapped, results


def apply(db: Session, scope: ImportScope, user: User, kind_name: str, results: list[RowResult], locale: str) -> None:
    if kind_name == "employees":
        _apply_employees(db, user, results, locale)
    elif kind_name == "balances":
        _apply_balances(db, scope, results)
    else:
        _apply_named(db, scope, user, kind_name, results)


def _apply_named(db: Session, scope: ImportScope, user: User, kind_name: str, results: list[RowResult]) -> None:
    """One transaction for the whole file."""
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


def _apply_employees(db: Session, user: User, results: list[RowResult], locale: str) -> None:
    """Each person goes through the same hiring as the form (account, staff row, profile), one by one."""
    from fastapi import HTTPException
    from app.api.v1.endpoints.employees import create_employee_with_user
    from app.schemas.employee import EmployeeCreateWithUser
    for result in results:
        if result.action != "create":
            continue
        values = result.values
        data = {k: values[k] for k in ("email", "phone", "position", "commission_percentage") if values.get(k) is not None}
        try:
            create_employee_with_user(EmployeeCreateWithUser(full_name=values["name"], **data), db, user, locale)
        except HTTPException:
            db.rollback()
            result.action, result.errors = "error", ["create_failed"]


def _apply_balances(db: Session, scope: ImportScope, results: list[RowResult]) -> None:
    """A loyalty record of type "import" per client brings the balance to the file's value."""
    from app.api.crud import crud_loyalty
    for result in results:
        if result.action != "update":
            continue
        change = result.existing
        try:
            crud_loyalty.create_loyalty_transaction(
                db, change["client_id"], scope.business_id, "import", float(change["points"]),
                cashback_amount=float(change["cashback"]) if change["cashback"] else None,
                cashback_currency=change["currency"] if change["cashback"] else None,
                description="Imported balance")
        except Exception:
            db.rollback()
            result.action, result.errors = "error", ["balance_failed"]
