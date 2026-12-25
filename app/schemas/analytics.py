from datetime import date
from typing import Literal, Optional, List, Dict, Any
from decimal import Decimal
from pydantic import ConfigDict, BaseModel, Field
from app.schemas.datetimes import UtcDatetime
from app.schemas.base import InputModel
class AttendanceSpecialistStats(BaseModel):
    specialist_id: int
    specialist_name: Optional[str] = None
    no_show: int
    late_cancel: int
    due_visits: int
    no_show_rate: Optional[float] = None


class AttendanceStats(BaseModel):
    """No-shows against visits that were due to happen (completed + no-show)."""
    no_show: int = 0
    late_cancel: int = 0
    due_visits: int = 0
    no_show_rate: Optional[float] = Field(None, description="0..1, null when nothing was due")
    by_specialist: List[AttendanceSpecialistStats] = Field(default_factory=list)


class VisitStatisticsResponse(BaseModel):
    total_visits: int
    visits_by_status: Dict[str, int]
    monthly_visits: List[Dict[str, Any]]
    average_duration_minutes: Optional[float] = None
    attendance: AttendanceStats = Field(default_factory=AttendanceStats)
class FinancialCurrencyValue(BaseModel):
    currency: str | None
    amount: Decimal | None
    average: Decimal | None
    count: int
    requires_review: bool = False


class FinancialQuoteSummary(BaseModel):
    revenue: float | None
    currency: str | None
    count: int
    by_currency: List[FinancialCurrencyValue]


class FinancialQuotePeriod(FinancialQuoteSummary):
    period: str
    year: int | None = None
    month: int | None = None


class FinancialClientQuote(BaseModel):
    client_id: int
    client_name: str
    amount: Decimal | None
    visit_count: int
    requires_review: bool = False


class FinancialCurrencyClients(BaseModel):
    currency: str | None
    clients: List[FinancialClientQuote]


class FinancialReportResponse(BaseModel):
    value_basis: Literal['quoted_service_price'] = 'quoted_service_price'
    currency: str | None = None
    total_revenue: float | None
    average_revenue_per_visit: float | None = None
    by_currency: List[FinancialCurrencyValue] = Field(default_factory=list)
    revenue_by_status: Dict[str, FinancialQuoteSummary]
    revenue_by_period: List[FinancialQuotePeriod]
    top_clients: List[Dict[str, Any]]
    top_clients_by_currency: List[FinancialCurrencyClients] = Field(default_factory=list)


class CurrencyMoneySlice(FinancialCurrencyValue):
    """Money of one row in one stored visit currency; count = priced visits."""
    client_count: int = 0


class EntityCurrencyValue(CurrencyMoneySlice):
    per_client: Decimal | None = None


class PopularService(BaseModel):
    service_id: int
    service_name: str
    visit_count: int
    # Filled only when the whole list is in one known currency; otherwise null, read by_currency.
    total_revenue: float | None
    average_price: float | None = None
    currency: str | None = None
    by_currency: List[CurrencyMoneySlice] = Field(default_factory=list)


class PopularServicesResponse(BaseModel):
    services: List[PopularService]


class ClientSpendingAverage(BaseModel):
    currency: str | None
    average: Decimal | None
    client_count: int
    requires_review: bool = False


class ClientStatisticsResponse(BaseModel):
    total_clients: int
    new_clients: int
    clients_by_gender: Dict[str, int]
    # average_spending / top_spenders only for one known currency, otherwise null / [].
    average_spending: Optional[float] = None
    top_spenders: List[Dict[str, Any]]
    currency: str | None = None
    average_spending_by_currency: List[ClientSpendingAverage] = Field(default_factory=list)
    top_spenders_by_currency: List[FinancialCurrencyClients] = Field(default_factory=list)


class PaymentMethodStats(BaseModel):
    total: float | None
    count: int
    percentage: float | None


class PaymentMethodCurrencyStats(BaseModel):
    total: Decimal | None
    count: int
    percentage: float | None


class PaymentCurrencyValue(BaseModel):
    currency: str | None
    total: Decimal | None
    count: int
    requires_review: bool = False
    payments_by_method: Dict[str, PaymentMethodCurrencyStats]


class PaymentStatisticsResponse(BaseModel):
    # Money fields only for one known currency; otherwise null, read by_currency.
    total_payments: float | None
    total_count: int
    payments_by_method: Dict[str, PaymentMethodStats]
    card_payments: PaymentMethodStats
    cash_payments: PaymentMethodStats
    transfer_payments: PaymentMethodStats
    other_payments: PaymentMethodStats
    currency: str | None = None
    by_currency: List[PaymentCurrencyValue] = Field(default_factory=list)


class AuditLogOut(BaseModel):
    id: int
    entity_type: str
    entity_id: int
    action: str
    user_id: Optional[int] = None
    user_name: Optional[str] = None
    changes: Optional[Dict[str, Any]] = None
    description: Optional[str] = None
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    created_at: UtcDatetime
    model_config = ConfigDict(from_attributes=True)
class ReportExportRequest(InputModel):
    report_type: Literal["financial", "visits", "services", "clients"]
    format: Literal["csv", "excel"] = "excel"
    date_from: Optional[UtcDatetime] = None
    date_to: Optional[UtcDatetime] = None
    specialist_id: Optional[int] = None
    include_charts: bool = Field(False, description="Include charts in Excel export")
class RetentionMetricsResponse(BaseModel):
    retention_7_days: float
    retention_30_days: float
    retention_90_days: float
    repeat_rate: float
    average_days_between_visits: Optional[float] = None
    total_clients: int
    repeat_clients: int
class CohortData(BaseModel):
    cohort_month: str
    total_clients: int
    month_0: Optional[float] = None
    month_1: Optional[float] = None
    month_2: Optional[float] = None
    month_3: Optional[float] = None
    month_4: Optional[float] = None
    month_5: Optional[float] = None
    month_6: Optional[float] = None
    month_7: Optional[float] = None
    month_8: Optional[float] = None
    month_9: Optional[float] = None
    month_10: Optional[float] = None
    month_11: Optional[float] = None
class CohortTableResponse(BaseModel):
    cohort_table: List[CohortData]
    total_cohorts: int
class TrendCurrencyValue(BaseModel):
    currency: str | None
    current_value: Decimal | None
    previous_value: Decimal | None
    change: Decimal | None
    change_percent: float | None
    trend_direction: str | None
    current_count: int
    previous_count: int
    requires_review: bool = False


class TrendsAnalysisResponse(BaseModel):
    metric: str
    comparison_type: str
    period_label: str
    # For revenue / average_check these stay filled only when every visit in
    # both periods has one known currency; otherwise null, read by_currency.
    current_value: float | None
    previous_value: float | None
    change: float | None
    change_percent: float | None
    trend_direction: str | None
    currency: str | None = None
    by_currency: List[TrendCurrencyValue] = Field(default_factory=list)


class ForecastData(BaseModel):
    period: str
    forecasted_value: float | None


class ForecastCurrencyPoint(BaseModel):
    period: str
    forecasted_value: Decimal | None


class ForecastCurrencyValue(BaseModel):
    currency: str | None
    requires_review: bool = False
    months: int
    forecast: List[ForecastCurrencyPoint]
    historical_average: Decimal | None
    last_value: Decimal | None


class ForecastResponse(BaseModel):
    forecast_type: str
    periods: int
    # Revenue: filled only for one known currency, otherwise null + by_currency.
    forecast: List[ForecastData]
    historical_average: float | None
    last_value: float | None
    currency: str | None = None
    by_currency: List[ForecastCurrencyValue] = Field(default_factory=list)


class ServiceAnalytics(BaseModel):
    service_id: int
    service_name: str
    visit_count: int
    # Money fields only when the whole answer is in one known currency.
    total_revenue: float | None
    average_price: float | None
    unique_clients: int
    ltv_per_client: float | None
    visits_per_client: float
    currency: str | None = None
    by_currency: List[EntityCurrencyValue] = Field(default_factory=list)


class SpecialistAnalytics(BaseModel):
    specialist_id: int
    specialist_name: str
    visit_count: int
    total_revenue: float | None
    average_check: float | None
    unique_clients: int
    revenue_per_client: float | None
    currency: str | None = None
    by_currency: List[EntityCurrencyValue] = Field(default_factory=list)


class ServiceAndSpecialistAnalyticsResponse(BaseModel):
    services: List[ServiceAnalytics]
    specialists: List[SpecialistAnalytics]
class InsightData(BaseModel):
    type: str  
    title: str
    message: str
    priority: str  
class SmartInsightsResponse(BaseModel):
    insights: List[InsightData]
class BenchmarkCurrencyValue(BaseModel):
    currency: str
    average_check: Decimal | None
    business_count: int
    visit_count: int


class AnonymousBenchmarksResponse(BaseModel):
    available: bool
    reason: Optional[str] = None
    business_type: Optional[str] = None
    business_count: Optional[int] = None
    # Only when every compared visit is in one known currency; else read by_currency
    # (a currency used by fewer than min_businesses salons is left out on purpose).
    average_check: Optional[float] = None
    currency: str | None = None
    by_currency: List[BenchmarkCurrencyValue] = Field(default_factory=list)
    average_visits_per_client: Optional[float] = None
    average_retention_rate: Optional[float] = None
    average_daily_load: Optional[float] = None


class SourceRevenue(BaseModel):
    currency: Optional[str] = None
    amount: Optional[Decimal] = None
    count: int
    requires_review: bool


class SourceReportRow(BaseModel):
    source: Optional[Literal["online", "staff", "import"]] = Field(None, description="null = unknown (older visits)")
    utm_source: Optional[str] = None
    utm_campaign: Optional[str] = None
    visits: int = Field(..., description="Booked, not deleted")
    completed: int
    lost: int = Field(..., description="Cancelled or no-show")
    revenue: list[SourceRevenue] = Field(default_factory=list, description="Completed visits, per currency")


class SourceReportResponse(BaseModel):
    rows: list[SourceReportRow]


class StaffLoadSlice(BaseModel):
    available_minutes: int
    booked_minutes: int


class StaffLoadWeekday(StaffLoadSlice):
    weekday: int = Field(description="0 = Monday, in the salon's time zone")


class StaffLoadHour(StaffLoadSlice):
    hour: int = Field(description="0-23, in the salon's time zone")


class StaffLoadMaster(BaseModel):
    specialist_id: int
    name: Optional[str] = None
    available_minutes: int = Field(description="Working time: schedule minus blocked time (breaks)")
    booked_minutes: int = Field(description="Booked inside working time, overlaps counted once")
    outside_minutes: int = Field(description="Booked outside working time")
    load_percent: Optional[float] = Field(None, description="booked / available; null without working time")
    by_weekday: list[StaffLoadWeekday]
    by_hour: list[StaffLoadHour]


class StaffLoadResponse(BaseModel):
    date_from: date
    date_to: date
    timezone: str
    masters: list[StaffLoadMaster]


class SalonVisitCounts(BaseModel):
    total: int
    completed: int
    no_show: int
    cancelled: int


class SalonMoney(BaseModel):
    currency: str
    amount: Decimal


class SalonSummaryNumbers(BaseModel):
    visits: SalonVisitCounts
    revenue: list[SalonMoney]
    new_clients: int


class SalonSummaryRow(SalonSummaryNumbers):
    id: int
    name: str
    active: bool


class SalonsSummaryResponse(BaseModel):
    date_from: date
    date_to: date
    salons: list[SalonSummaryRow]
    totals: SalonSummaryNumbers


class FunnelCounts(BaseModel):
    opened: int = 0
    service: int = 0
    time: int = 0
    booked: int = 0


class FunnelDay(FunnelCounts):
    day: date


class FunnelSource(FunnelCounts):
    source: str = Field(..., description='utm_source of the booking link, "" for the plain link')


class BookingFunnelResponse(BaseModel):
    """R20: online booking page, step by step, by salon-local day and link source."""
    days: list[FunnelDay]
    sources: list[FunnelSource]
    totals: FunnelCounts
