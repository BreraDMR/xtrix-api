"""Visits and revenue by where the visits came from (I5a): source and the UTM of the booking link.

Booked = every visit that is not deleted; came = completed; revenue = completed visits' stored prices, per
currency, by the money_slices rules (never across currencies, broken prices flag the slice for review).
Visits without a source (older ones) form their own row.
"""
from datetime import date, datetime, time
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.core.money_slices import grouped_quotes
from app.db.models.visit import Visit


def _filters(business_id: Optional[int], date_from: Optional[date], date_to: Optional[date]):
    filters = [Visit.deleted_at.is_(None)]
    if business_id is not None:
        filters.append(Visit.business_id == business_id)
    if date_from is not None:
        filters.append(Visit.date_start >= datetime.combine(date_from, time.min))
    if date_to is not None:
        filters.append(Visit.date_start <= datetime.combine(date_to, time.max))
    return filters


def source_report(db: Session, business_id: Optional[int], date_from: Optional[date], date_to: Optional[date]) -> list[dict]:
    keys = (Visit.source.label("source"), Visit.utm_source.label("utm_source"), Visit.utm_campaign.label("utm_campaign"))
    filters = _filters(business_id, date_from, date_to)
    rows: dict[tuple, dict] = {}
    counted = (db.query(*keys, func.count().label("visits"),
                        func.count().filter(Visit.status == "completed").label("completed"),
                        func.count().filter(Visit.status.in_(("cancelled", "no_show"))).label("lost"))
               .filter(*filters).group_by(*keys).all())
    for row in counted:
        key = (row.source, row.utm_source, row.utm_campaign)
        rows[key] = {"source": row.source, "utm_source": row.utm_source, "utm_campaign": row.utm_campaign,
                     "visits": int(row.visits), "completed": int(row.completed), "lost": int(row.lost), "revenue": []}
    for entry in grouped_quotes(db, keys, [*filters, Visit.status == "completed"]):
        if entry["key"] in rows:
            rows[entry["key"]]["revenue"] = [
                {"currency": item["currency"], "amount": item["amount"], "count": item["count"],
                 "requires_review": item["requires_review"]} for item in entry["by_currency"]]
    # most visits first; the unknown source last among equals
    return sorted(rows.values(), key=lambda row: (-row["visits"], row["source"] is None, row["source"] or "",
                                                  row["utm_source"] or "", row["utm_campaign"] or ""))
