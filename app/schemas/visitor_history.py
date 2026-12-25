"""Explicit public history fields. CRM records and action eligibility do not belong here."""
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.datetimes import UtcDatetime
from app.schemas.limits import Currency


class _PublicHistoryModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra='forbid')


class VisitorHistoryMoney(_PublicHistoryModel):
    amount: Decimal = Field(allow_inf_nan=False)
    currency: Currency


class VisitorHistoryBusiness(_PublicHistoryModel):
    name: str
    address: str | None
    phone: str | None
    email: str | None
    timezone: str | None
    # R5: online cancel and reschedule close this many hours before a visit; 0 - when it starts
    cancel_window_hours: int = 24
    # W89: the salon's online booking address while booking is on - "book again" from history
    booking_slug: str | None = None


class VisitorHistoryItem(_PublicHistoryModel):
    id: int
    position: int
    service_name: str | None
    start: UtcDatetime
    end: UtcDatetime
    duration_minutes: int
    staff_name: str | None
    price: VisitorHistoryMoney | None


class VisitorHistoryVisit(_PublicHistoryModel):
    id: int
    business_id: int
    business: VisitorHistoryBusiness
    start: UtcDatetime
    end: UtcDatetime | None
    service_name: str | None
    status: str | None
    confirmed_at: UtcDatetime | None
    staff_name: str | None
    price: VisitorHistoryMoney | None
    items: tuple[VisitorHistoryItem, ...]
    # W89: services to book again, in visit order - only those the salon still offers; null while
    # its online booking is off. Public ids (the booking page lists them); raw line ids stay internal.
    rebook_service_ids: tuple[int, ...] | None = None


class VisitorHistoryCursor(_PublicHistoryModel):
    date_start: UtcDatetime
    id: int = Field(gt=0, strict=True)
    as_of: UtcDatetime | None = None


class VisitorHistoryPage(_PublicHistoryModel):
    entries: tuple[VisitorHistoryVisit, ...]
    next_cursor: VisitorHistoryCursor | None
