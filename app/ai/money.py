"""Money answers for the assistant (E2): the server counts, the model only repeats.

Only for the owner (as the money screens and messaging: `messaging.may_send`) and only when the request
is about money or no-shows, so ordinary requests keep the minimal context. Revenue is the stored price of
completed visits per currency - the financial report's rule: no FX, a visit in an unknown currency is
counted but never summed. Periods are calendar ones in the salon's time zone.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.ai import messaging
from app.api.core.money_slices import from_cents, quote_cents, quote_currency
from app.api.core.permissions import get_user_business_id
from app.db.models.user import User
from app.db.models.visit import Visit

# stems at the start of a word, after lowercasing; en, ru, cs, pl, de
_STEMS = ("revenue", "income", "earn", "turnover", "sales", "money", "no-show", "noshow", "no show",
          "выручк", "доход", "заработ", "оборот", "касс", "денег", "деньг", "неяв", "не приш", "не пришл",
          "tržb", "trzb", "příj", "prij", "výdělek", "vydelek", "obrat", "nepřiš", "neprisl", "nedostav",
          "przych", "utarg", "obrót", "obrot", "zarob", "nieobecn", "nie przysz",
          "umsatz", "einnahm", "verdien", "nicht erschien", "nichterschein")
_MONEY = re.compile(r"(?<![\w])(" + "|".join(re.escape(s) for s in _STEMS) + ")", re.UNICODE)

NOTE = ("Revenue = stored prices of completed visits, per currency, never converted. Salary to pay and debtors "
        "are not available here yet.")


def is_money_question(text: str) -> bool:
    return bool(_MONEY.search((text or "").lower()))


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


def money_block(db: Session, user: User, text: str, local_now: datetime) -> Optional[dict]:
    if not is_money_question(text) or not messaging.may_send(db, user):
        return None
    business_id = get_user_business_id(user, db)
    day = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = day - timedelta(days=day.weekday())
    month = day.replace(day=1)
    next_month = (month + timedelta(days=32)).replace(day=1)
    last_month = (month - timedelta(days=1)).replace(day=1)
    return {
        "today": _period(db, business_id, day, day + timedelta(days=1)),
        "this_week": _period(db, business_id, week, week + timedelta(days=7)),
        "this_month": _period(db, business_id, month, next_month),
        "last_month": _period(db, business_id, last_month, month),
        "note": NOTE,
    }
