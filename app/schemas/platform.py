from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.base import InputModel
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


class ManualSubscriptionIn(InputModel):
    """A platform admin connects a salon by hand while online payment is off (XT-1232)."""
    model_config = ConfigDict(extra="forbid")
    owner_email: str = Field(..., min_length=3, max_length=254, description="The salon owner's (payer's) login e-mail")
    offer_code: str = Field(..., min_length=1, max_length=64, description="An approved offer from GET /offers")
    period_end: date = Field(..., description="Last day of access, inclusive (UTC); tomorrow at the earliest, at most 400 days ahead")

    @field_validator("period_end")
    @classmethod
    def _ahead(cls, value: date) -> date:
        from app.api.core.clock import utcnow
        today = utcnow().date()
        if value <= today or (value - today).days > 400:
            raise ValueError("period_end must be after today and at most 400 days ahead")
        return value


class ManualSubscriptionOut(BaseModel):
    id: int
    user_id: int
    owner_email: str
    business_name: str | None = None
    offer_code: str
    product: str
    # the moment access ends: the day after period_end, 00:00 UTC
    period_end: UtcDatetime
    created_at: UtcDatetime | None = None
