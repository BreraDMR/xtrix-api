from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from app.schemas.datetimes import UtcDatetime


class PlatformSalonStats(BaseModel):
    """One salon's load over the asked period. Counts only - never client data."""
    business_id: int
    name: str
    is_demo: bool
    created_at: UtcDatetime | None = None
    owner_email: str | None = None
    staff: int
    clients: int
    visits_period: int
    visits_total: int
    messages_sent: int
    messages_failed: int
    ai_requests: int
    ai_failed: int
    files: int
    file_bytes: int
    # failed messages plus failed AI requests in the period
    errors: int


class PlatformTotals(BaseModel):
    businesses: int
    visits_period: int
    messages_sent: int
    messages_failed: int
    ai_requests: int
    ai_failed: int
    files: int
    file_bytes: int
    errors: int


class PlatformStatsOut(BaseModel):
    days: int
    totals: PlatformTotals
    items: list[PlatformSalonStats]
    total: int
    page: int
    per_page: int
    pages: int


class PlatformSignupDay(BaseModel):
    day: date
    salons: int


class PlatformRevenue(BaseModel):
    currency: str
    amount: Decimal


class PlatformGrowthOut(BaseModel):
    """XT-1154: how the platform grows over the last `days` days. Demo salons are left out of the sign-ups."""
    days: int
    signups: list[PlatformSignupDay]
    signups_total: int
    trials_started: int
    trials_ended: int
    # of the trials that ended in the period, the people who pay now or paid after the trial
    trials_converted: int
    conversion_rate: float | None = None
    # people whose first paid subscription started in the period
    new_paying: int
    active_paying: int
    # people whose paid subscription was cancelled in the period and who pay for nothing now
    churned: int
    churn_rate: float | None = None
    # successful subscription payments in the period, per currency, never converted
    revenue: list[PlatformRevenue]
