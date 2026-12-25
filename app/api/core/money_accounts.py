"""Balances and statements of the salon's money accounts (I3).

An account's money is its opening balance and, from its opening date on:
- completed visits paid by one of its payment methods, in its currency (stored price, as the finance report reads it);
- the tips of those visits, paid together with them, as their own lines;
- expenses paid by one of its methods, in its currency;
- product sales paid by one of its methods, in its currency, unless voided (I4b);
- its own entries (transfers, manual income or outgoings, imported bank lines).
Visits and expenses stay where they are; changing one changes the balance right away.
"""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy import Numeric, String, and_, case, cast
from sqlalchemy.orm import Session

from app.api.core.bank_statements import BankLine
from app.api.core.money_slices import quote_currency, received_cents
from app.db.models.expense import Expense
from app.db.models.stock import ProductSale
from app.db.models.money_account import MoneyAccount, MoneyAccountEntry
from app.db.models.visit import Visit

CENT = Decimal("0.01")


def _start(account: MoneyAccount) -> datetime:
    return datetime.combine(account.opening_date, time.min)


def _visit_rows(db: Session, account: MoneyAccount, until: Optional[datetime]):
    methods = list(account.payment_methods or [])
    if not methods:
        return []
    cents = received_cents()
    query = (db.query(Visit.id, Visit.date_start, cents.label("cents"))
             .filter(Visit.business_id == account.business_id, Visit.deleted_at.is_(None),
                     Visit.status == "completed", Visit.payment_method.in_(methods),
                     quote_currency() == account.currency, Visit.date_start >= _start(account), cents.is_not(None)))
    if until is not None:
        query = query.filter(Visit.date_start < until)
    return [("visit", row.id, row.date_start, (Decimal(row.cents) / 100).quantize(CENT)) for row in query]


def _tip_rows(db: Session, account: MoneyAccount, until: Optional[datetime]):
    methods = list(account.payment_methods or [])
    if not methods:
        return []
    query = (db.query(Visit.id, Visit.date_start, Visit.tip_amount)
             .filter(Visit.business_id == account.business_id, Visit.deleted_at.is_(None),
                     Visit.status == "completed", Visit.payment_method.in_(methods),
                     Visit.currency_snapshot == account.currency, Visit.date_start >= _start(account),
                     Visit.tip_amount > 0))
    if until is not None:
        query = query.filter(Visit.date_start < until)
    return [("tip", row.id, row.date_start, Decimal(row.tip_amount).quantize(CENT)) for row in query]


def _expense_rows(db: Session, account: MoneyAccount, until: Optional[datetime]):
    methods = list(account.payment_methods or [])
    if not methods:
        return []
    exact = case((and_(Expense.amount.is_not(None), Expense.amount < float("inf")),
                  cast(cast(Expense.amount, String()), Numeric())), else_=None)
    query = (db.query(Expense.id, Expense.expense_date, exact.label("amount"))
             .filter(Expense.business_id == account.business_id, Expense.payment_method.in_(methods),
                     Expense.currency == account.currency, Expense.expense_date >= _start(account),
                     exact.is_not(None)))
    if until is not None:
        query = query.filter(Expense.expense_date < until)
    return [("expense", row.id, row.expense_date, -Decimal(row.amount).quantize(CENT)) for row in query]


def _sale_rows(db: Session, account: MoneyAccount, until: Optional[datetime]):
    methods = list(account.payment_methods or [])
    if not methods:
        return []
    query = (db.query(ProductSale.id, ProductSale.sold_at, ProductSale.total)
             .filter(ProductSale.business_id == account.business_id, ProductSale.voided_at.is_(None),
                     ProductSale.payment_method.in_(methods), ProductSale.currency == account.currency,
                     ProductSale.sold_at >= _start(account)))
    if until is not None:
        query = query.filter(ProductSale.sold_at < until)
    return [("sale", row.id, row.sold_at, Decimal(row.total).quantize(CENT)) for row in query]


def _entry_rows(db: Session, account: MoneyAccount, until: Optional[datetime]):
    query = db.query(MoneyAccountEntry).filter(MoneyAccountEntry.account_id == account.id)
    if until is not None:
        query = query.filter(MoneyAccountEntry.occurred_at < until)
    return [(_ENTRY_KINDS.get(entry.kind, entry.kind), entry.id, entry.occurred_at,
             Decimal(entry.amount).quantize(CENT), entry) for entry in query]


_ENTRY_KINDS = {"manual": "entry", "transfer": "transfer", "import": "import"}
_ORDER = {"visit": 0, "tip": 1, "sale": 2, "expense": 3, "transfer": 4, "entry": 5, "import": 6}


def movements(db: Session, account: MoneyAccount, until: Optional[datetime] = None) -> list[dict]:
    rows = [*_visit_rows(db, account, until), *_tip_rows(db, account, until), *_sale_rows(db, account, until), *_expense_rows(db, account, until),
            *_entry_rows(db, account, until)]
    lines = []
    for row in rows:
        kind, ref, when, amount = row[:4]
        entry = row[4] if len(row) > 4 else None
        lines.append({"kind": kind, "ref_id": ref, "date": when, "amount": amount,
                      "note": entry.note if entry is not None else None,
                      "counterpart_account_id": entry.counterpart_account_id if entry is not None else None})
    lines.sort(key=lambda line: (line["date"], _ORDER[line["kind"]], line["ref_id"]))
    return lines


def balance(db: Session, account: MoneyAccount) -> Decimal:
    total = Decimal(account.opening_balance or 0)
    for line in movements(db, account):
        total += line["amount"]
    return total.quantize(CENT)


def statement(db: Session, account: MoneyAccount, date_from: Optional[date], date_to: Optional[date]) -> dict:
    """The movements between two days (both included), with the balance before and after each."""
    lines = movements(db, account)
    start = datetime.combine(date_from, time.min) if date_from else None
    end = datetime.combine(date_to, time.max) if date_to else None
    running = Decimal(account.opening_balance or 0)
    opening = running
    shown = []
    for line in lines:
        if start is not None and line["date"] < start:
            running += line["amount"]
            opening = running
            continue
        if end is not None and line["date"] > end:
            break
        running += line["amount"]
        shown.append({**line, "balance": running.quantize(CENT)})
    return {"opening_balance": opening.quantize(CENT), "closing_balance": running.quantize(CENT), "lines": shown}


def method_taken(db: Session, business_id: int, methods: list[str], except_id: Optional[int] = None) -> bool:
    """Another live account of the salon already takes one of these payment methods."""
    query = db.query(MoneyAccount).filter(MoneyAccount.business_id == business_id, MoneyAccount.archived_at.is_(None))
    if except_id is not None:
        query = query.filter(MoneyAccount.id != except_id)
    return any(set(methods) & set(other.payment_methods or []) for other in query)





MATCH_DAYS = 3


def reconcile(db: Session, account: MoneyAccount, bank_lines: list[BankLine]) -> list[dict]:
    """What each bank line is for the account.

    `duplicate` - imported before; `other_currency` - not the account's currency; `matched` - a movement the
    account already has (same amount, within three days, nearest day first; one movement explains one line);
    `new` - nothing explains it.
    """
    known = movements(db, account)
    imported = {entry.external_ref for entry in db.query(MoneyAccountEntry.external_ref).filter(
        MoneyAccountEntry.account_id == account.id, MoneyAccountEntry.external_ref.is_not(None))}
    free = [line for line in known if line["kind"] != "import"]
    used: set[tuple[str, int]] = set()
    window = timedelta(days=MATCH_DAYS)
    result = []
    for bank in bank_lines:
        row = {"date": bank.day, "amount": bank.amount, "note": bank.note, "external_ref": bank.external_ref,
               "match_kind": None, "match_ref_id": None}
        if bank.external_ref in imported:
            row["status"] = "duplicate"
        elif bank.currency and bank.currency != account.currency:
            row["status"] = "other_currency"
        else:
            day = datetime.combine(bank.day, time(12))
            candidates = [line for line in free if (line["kind"], line["ref_id"]) not in used
                          and line["amount"] == bank.amount and abs(line["date"] - day) <= window + timedelta(hours=12)]
            if candidates:
                best = min(candidates, key=lambda line: abs(line["date"].date() - bank.day))
                used.add((best["kind"], best["ref_id"]))
                row.update(status="matched", match_kind=best["kind"], match_ref_id=best["ref_id"])
            else:
                row["status"] = "new"
        result.append(row)
    return result
