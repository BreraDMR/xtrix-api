"""Money answers for the assistant (E2): the server counts, the model only repeats.

Only for the owner (as the money screens and messaging: `messaging.may_send`) and only when the request
is about money or no-shows, so ordinary requests keep the minimal context. Revenue is the stored price of
completed visits per currency - the financial report's rule: no FX, a visit in an unknown currency is
counted but never summed. Periods are calendar ones in the salon's time zone.

A question about pay also gets what is left to pay to the staff: saved payroll calculations minus the payments.
Nothing is counted here, so a period without a calculation is simply not in it.

A question about debts gets who owes the salon for completed visits (R2), by the one count in `debts`.
"""
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.ai import messaging
from app.api.core.money_slices import from_cents, quote_cents, quote_currency
from app.api.core.permissions import get_user_business_id
from app.db.models.employee import Employee
from app.db.models.salary_calculation import SalaryCalculation
from app.db.models.user import User
from app.db.models.visit import Visit

# stems at the start of a word, after lowercasing; en, ru, cs, pl, de
_STEMS = ("revenue", "income", "earn", "turnover", "sales", "money", "no-show", "noshow", "no show",
          "выручк", "доход", "заработ", "оборот", "касс", "денег", "деньг", "неяв", "не приш", "не пришл",
          "tržb", "trzb", "příj", "prij", "výdělek", "vydelek", "obrat", "nepřiš", "neprisl", "nedostav",
          "przych", "utarg", "obrót", "obrot", "zarob", "nieobecn", "nie przysz",
          "umsatz", "einnahm", "verdien", "nicht erschien", "nichterschein")
_MONEY = re.compile(r"(?<![\w])(" + "|".join(re.escape(s) for s in _STEMS) + ")", re.UNICODE)

_PAY_STEMS = ("salar", "payroll", "wage", "зарплат", "зарплт", "оклад", "выплат", "mzd", "výplat", "vyplat",
              "wynagrodz", "pensj", "wypłat", "wyplat", "gehalt", "gehält", "gehaelt", "lohn", "löhn", "loehn")
_PAY = re.compile(r"(?<![\w])(" + "|".join(re.escape(s) for s in _PAY_STEMS) + ")", re.UNICODE)

_DEBT_STEMS = ("debt", "owe", "owing", "unpaid", "долг", "должн", "должен", "должна", "задолж", "неоплач",
               "dluh", "dluž", "dluz", "nezaplac", "nezaplat", "dług", "dlug", "dłuż", "dluz", "zaległ", "zalegl",
               "nieopłac", "schuld", "unbezahl")
_DEBT = re.compile(r"(?<![\w])(" + "|".join(re.escape(s) for s in _DEBT_STEMS) + ")", re.UNICODE)

NOTE = "Revenue = stored prices of completed visits, per currency, never converted."
DEBT_NOTE = ("Owed = completed visits not fully paid: the price after discounts and bonuses minus what was paid, per "
             "currency, never converted. A visit marked paid counts as paid in full; a visit with amounts to check "
             "is not included.")
PAY_NOTE = ("Left to pay by the saved payroll calculations, per currency, never converted. A period that has not been "
            "calculated yet is not included. A draft can still change when it is recounted.")
# the model needs the sums and a few names, not the whole staff list
PAY_ROWS = 20


def is_pay_question(text: str) -> bool:
    return bool(_PAY.search((text or "").lower()))


def is_debt_question(text: str) -> bool:
    return bool(_DEBT.search((text or "").lower()))


def is_money_question(text: str) -> bool:
    return bool(_MONEY.search((text or "").lower())) or is_pay_question(text) or is_debt_question(text)


def _utc(local: datetime) -> datetime:
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def _period(db: Session, business_id: int, start_local: datetime, end_local: datetime) -> dict:
    window = (Visit.business_id == business_id, Visit.deleted_at.is_(None),
              Visit.date_start >= _utc(start_local), Visit.date_start < _utc(end_local))
    currency = quote_currency()
    cents = quote_cents(currency)
    rows = (db.query(currency.label("currency"), func.count(Visit.id), func.sum(cents))
            .filter(*window, Visit.status == "completed").group_by(currency).all())
    revenue = []
    for code, count, total in sorted(rows, key=lambda row: (row[0] is None, row[0] or "")):
        if code is None:
            revenue.append({"currency": None, "amount": None, "visits": int(count)})
        else:
            revenue.append({"currency": code, "amount": f"{from_cents(total or 0):.2f}", "visits": int(count)})
    no_show = db.query(func.count(Visit.id)).filter(*window, Visit.status == "no_show").scalar() or 0
    return {"from": start_local.date().isoformat(), "to": (end_local - timedelta(days=1)).date().isoformat(),
            "revenue": revenue, "no_show": int(no_show)}


def _salary_to_pay(db: Session, business_id: int) -> dict:
    # periods of one person never overlap (calculate_salary refuses that), so the sums don't count anything twice
    left = SalaryCalculation.total_with_adjustments_exact - SalaryCalculation.paid_amount_exact
    mine = (SalaryCalculation.business_id_snapshot == business_id, SalaryCalculation.currency.is_not(None), left > 0)
    total = (db.query(SalaryCalculation.currency, func.sum(left), func.count(SalaryCalculation.id)).filter(*mine)
             .group_by(SalaryCalculation.currency).order_by(SalaryCalculation.currency).all())
    rows = (db.query(SalaryCalculation, User.full_name, left.label("to_pay"))
            .join(Employee, Employee.id == SalaryCalculation.employee_id)
            .join(User, User.id == Employee.employee_user_id).filter(*mine)
            .order_by(SalaryCalculation.period_end.desc(), SalaryCalculation.id).limit(PAY_ROWS).all())
    block = {
        "total": [{"currency": code, "amount": f"{amount:.2f}"} for code, amount, _count in total],
        "employees": [{"name": name, "from": calc.period_start.date().isoformat(), "to": calc.period_end.date().isoformat(),
                       "currency": calc.currency, "to_pay": f"{to_pay:.2f}", "paid": f"{calc.paid_amount_exact:.2f}",
                       "status": calc.status} for calc, name, to_pay in rows],
        "note": PAY_NOTE,
    }
    more = sum(count for _code, _amount, count in total) - len(rows)
    if more > 0:
        block["not_shown"] = int(more)  # in the total, just not listed
    # calculations from before currencies: the amount can't be trusted, so it is only counted
    unclear = (db.query(func.count(SalaryCalculation.id)).join(Employee, Employee.id == SalaryCalculation.employee_id)
               .filter(Employee.business_id == business_id, SalaryCalculation.currency.is_(None),
                       SalaryCalculation.is_paid.is_(False)).scalar() or 0)
    if unclear:
        block["need_review"] = int(unclear)
    return block


def _debts(db: Session, business_id: int) -> dict:
    from app.api.core import debts
    from app.db.models.client import Client
    owed = debts.client_debts(db, business_id)
    total: dict[str, Decimal] = {}
    for per in owed.values():
        for code, value in per.items():
            total[code] = total.get(code, Decimal("0.00")) + value
    names = dict(db.query(Client.id, Client.full_name).filter(Client.id.in_(owed))) if owed else {}
    # the biggest debts first, by the sum of the amounts only to order them - never shown summed
    ordered = sorted(owed.items(), key=lambda item: (-sum(item[1].values()), names.get(item[0]) or ""))
    block = {
        "total": [{"currency": code, "amount": f"{total[code]:.2f}"} for code in sorted(total)],
        "clients": len(owed),
        "debtors": [{"name": names.get(client_id), "owed": [{"currency": code, "amount": f"{per[code]:.2f}"}
                                                            for code in sorted(per)]}
                    for client_id, per in ordered[:PAY_ROWS]],
        "note": DEBT_NOTE,
    }
    if len(owed) > PAY_ROWS:
        block["not_shown"] = len(owed) - PAY_ROWS
    return block


def money_block(db: Session, user: User, text: str, local_now: datetime) -> Optional[dict]:
    if not is_money_question(text) or not messaging.may_send(db, user):
        return None
    business_id = get_user_business_id(user, db)
    day = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = day - timedelta(days=day.weekday())
    month = day.replace(day=1)
    next_month = (month + timedelta(days=32)).replace(day=1)
    last_month = (month - timedelta(days=1)).replace(day=1)
    block = {
        "today": _period(db, business_id, day, day + timedelta(days=1)),
        "this_week": _period(db, business_id, week, week + timedelta(days=7)),
        "this_month": _period(db, business_id, month, next_month),
        "last_month": _period(db, business_id, last_month, month),
        "note": NOTE,
    }
    if is_pay_question(text):
        block["salary_to_pay"] = _salary_to_pay(db, business_id)
    if is_debt_question(text):
        block["debts"] = _debts(db, business_id)
    return block
