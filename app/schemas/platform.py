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
