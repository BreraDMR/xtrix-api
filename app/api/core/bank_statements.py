"""Reading a bank statement file (I3c): CSV with a header row, or the Czech ABO/GPC fixed-width export.

Only reading here: every line becomes (day, signed amount, note, the bank's id of the line, currency).
What the lines mean for an account - reconciliation - is in `money_accounts`.
"""
import csv
import hashlib
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional

MAX_BYTES = 1024 * 1024
MAX_LINES = 2000

# ISO 4217 numeric codes the salons use; GPC writes them as four digits ("0203")
_GPC_CURRENCIES = {"203": "CZK", "978": "EUR", "840": "USD", "985": "PLN", "826": "GBP", "348": "HUF", "946": "RON",
                   "756": "CHF", "980": "UAH"}

_HEADERS = {
    "date": {"date", "datum", "дата", "booking date", "datum zaúčtování", "datum zauctovani", "datum provedení",
             "datum splatnosti", "value date", "transaction date"},
    "amount": {"amount", "částka", "castka", "objem", "сумма", "suma", "kwota", "betrag", "částka v měně účtu"},
    "note": {"note", "message", "zpráva", "zprava", "zpráva pro příjemce", "poznámka", "poznamka", "popis",
             "description", "назначение", "комментарий", "tytuł", "verwendungszweck", "název protiúčtu",
             "protiúčet", "counterparty"},
    "ref": {"id", "id transakce", "id pohybu", "transaction id", "reference", "id operace", "číslo transakce"},
    "currency": {"currency", "měna", "mena", "валюта", "waluta", "währung"},
}


class StatementError(Exception):
    def __init__(self, code: str, status_code: int = 422):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


@dataclass
class BankLine:
    day: date
    amount: Decimal
    note: Optional[str]
    external_ref: str
    currency: Optional[str]


def _text(content: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1250"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise StatementError("statement_unreadable")


def _fingerprint(day: date, amount: Decimal, note: Optional[str], seen: dict) -> str:
    """For files without the bank's ids: the same line of the same file gets the same ref again."""
    key = f"{day.isoformat()}|{amount}|{(note or '').strip().lower()}"
    seen[key] = seen.get(key, 0) + 1
    return "h:" + hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()[:40]


def _gpc_day(raw: str) -> Optional[date]:
    try:
        return datetime.strptime(raw, "%d%m%y").date()
    except ValueError:
        return None


def _parse_gpc(text: str) -> list[BankLine]:
    lines: list[BankLine] = []
    seen: dict = {}
    for raw in text.splitlines():
        if raw.startswith("078") and lines:
            # the first part of the message for the payee, under its transaction
            extra = raw[3:].strip()
            if extra:
                lines[-1].note = " ".join(part for part in (lines[-1].note, extra) if part)[:300]
            continue
        if not raw.startswith("075"):
            continue
        if len(raw) < 122:
            raise StatementError("statement_unreadable")
        try:
            amount = (Decimal(raw[48:60]) / 100).quantize(Decimal("0.01"))
        except InvalidOperation:
            raise StatementError("statement_unreadable") from None
        code = raw[60]
        if code in ("1", "5"):        # debit, or a reversed credit
            amount = -amount
        elif code not in ("2", "4"):  # credit, or a reversed debit
            raise StatementError("statement_unreadable")
        day = _gpc_day(raw[122:128]) or _gpc_day(raw[91:97])
        if day is None:
            raise StatementError("statement_unreadable")
        note = raw[97:117].strip() or None
        tx_id = raw[35:48].strip().lstrip("0")
        currency = _GPC_CURRENCIES.get(raw[118:122].strip().lstrip("0"))
        lines.append(BankLine(day=day, amount=amount, note=note, currency=currency,
                              external_ref=tx_id or _fingerprint(day, amount, note, seen)))
    return lines


def _csv_day(raw: str) -> date:
    raw = raw.strip()
    for pattern in ("%Y-%m-%d", "%d.%m.%Y", "%d. %m. %Y", "%d/%m/%Y", "%d.%m.%y", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    raise StatementError("statement_unreadable")


def _csv_amount(raw: str) -> Decimal:
    cleaned = re.sub(r"[\s ']", "", raw)
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".") if cleaned.rfind(",") > cleaned.rfind(".") \
            else cleaned.replace(",", "")
    else:
        cleaned = cleaned.replace(",", ".")
    try:
        return Decimal(cleaned).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise StatementError("statement_unreadable") from None


def _parse_csv(text: str) -> list[BankLine]:
    sample = text[:4096]
    delimiter = max((";", ",", "\t"), key=sample.count)
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    # banks put a few lines about the account above the table: the header is the first row naming a date and an amount
    for index, row in enumerate(rows[:20]):
        names = [cell.strip().strip('"').lower() for cell in row]
        columns = {}
        for field, aliases in _HEADERS.items():
            for position, name in enumerate(names):
                if name in aliases and field not in columns:
                    columns[field] = position
        if "date" in columns and "amount" in columns:
            break
    else:
        raise StatementError("statement_unreadable")
    lines: list[BankLine] = []
    seen: dict = {}
    for row in rows[index + 1:]:
        if not any(cell.strip() for cell in row):
            continue
        if len(row) <= max(columns.values()):
            raise StatementError("statement_unreadable")
        day = _csv_day(row[columns["date"]])
        amount = _csv_amount(row[columns["amount"]])
        note = row[columns["note"]].strip()[:300] or None if "note" in columns else None
        ref = row[columns["ref"]].strip()[:60] if "ref" in columns else ""
        currency = row[columns["currency"]].strip().upper() or None if "currency" in columns else None
        lines.append(BankLine(day=day, amount=amount, note=note, currency=currency,
                              external_ref=ref or _fingerprint(day, amount, note, seen)))
    return lines


def parse(content: bytes) -> tuple[str, list[BankLine]]:
    if len(content) > MAX_BYTES:
        raise StatementError("statement_too_large", 413)
    text = _text(content)
    if "\x00" in text:
        raise StatementError("statement_unreadable")
    if text.lstrip().startswith(("074", "075")):
        kind, lines = "gpc", _parse_gpc(text)
    else:
        kind, lines = "csv", _parse_csv(text)
    if not lines:
        raise StatementError("statement_unreadable")
    if len(lines) > MAX_LINES:
        raise StatementError("statement_too_large", 413)
    return kind, lines
