from datetime import date, datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from app.api.core.section_access import reports_business_id, reports_reader, require_section
from sqlalchemy.orm import Session
from app.api import deps
from app.api.private_routes import NoStoreRoute
from app.schemas.datetimes import UtcDatetime
from app.api.core.i18n import _
from app.api.core.analytics import (
    get_visit_statistics,
    get_financial_report,
    get_popular_services,
    get_client_statistics,
    get_payment_statistics,
)
from app.api.core.advanced_analytics import (
    get_retention_metrics,
    get_client_cohorts,
    get_trends_analysis,
    get_forecast,
    get_service_and_specialist_analytics,
    get_smart_insights,
    get_anonymous_benchmarks,
)
from app.api.core.redis_client import (
    cache_analytics, get_cached_analytics,
)
from app.api.core.export import export_to_csv, export_to_excel
from app.db.models.user import User
from app.api.core.visit_sources import source_report
from app.api.core import booking_funnel
from app.schemas.analytics import (
    StaffLoadResponse,
    SalonsSummaryResponse,
    BookingFunnelResponse,
    SourceReportResponse,
    VisitStatisticsResponse,
    FinancialReportResponse,
    PopularServicesResponse,
    ClientStatisticsResponse,
    PaymentStatisticsResponse,
    ReportExportRequest,
    RetentionMetricsResponse,
    CohortTableResponse,
    TrendsAnalysisResponse,
    ForecastResponse,
    ServiceAndSpecialistAnalyticsResponse,
    SmartInsightsResponse,
    AnonymousBenchmarksResponse,
)
from app.api.core.permissions import get_user_business_id
from app.api.middleware.rate_limit import limiter, EXPORT_LIMIT
router = APIRouter(route_class=NoStoreRoute)


def _require_financials(current_user: User, db: Session, locale: str) -> None:
    from app.api.core.permissions import can_view_financials

    if not can_view_financials(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))


def _scope(current_user: User, db: Session, requested_specialist_id: Optional[int] = None):
    """(specialist_id, business_id) whose numbers the caller may see.

    Platform admin: anything. Business owner: their business (or one of its people).
    Everyone else: only their own numbers, inside their business if they have one.
    """
    if current_user.role == "admin":
        return requested_specialist_id, None
    business_id = get_user_business_id(current_user, db)
    if business_id and current_user.role == "business_owner":
        from app.api.core.permissions import check_specialist_in_scope
        if requested_specialist_id:
            if not check_specialist_in_scope(db, current_user, requested_specialist_id):
                # somebody else's person - say no instead of quietly showing the whole business
                raise HTTPException(status_code=403, detail=_("not_allowed"))
            return requested_specialist_id, business_id
        return None, business_id
    # W54: a role with "reports" reads the whole salon, or one of its people
    salon_id = reports_business_id(db, current_user)
    if salon_id:
        from app.api.core.permissions import check_specialist_in_scope
        if requested_specialist_id and not check_specialist_in_scope(db, current_user, requested_specialist_id):
            raise HTTPException(status_code=403, detail=_("not_allowed"))
        return requested_specialist_id, salon_id
    return current_user.id, business_id
@router.get("/visits/statistics", response_model=VisitStatisticsResponse)
def get_visits_statistics(
    specialist_id: Optional[int] = Query(None),
    client_id: Optional[int] = Query(None),
    date_from: Optional[UtcDatetime] = Query(None),
    date_to: Optional[UtcDatetime] = Query(None),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    specialist_id, business_id = _scope(current_user, db, specialist_id)
    cache_key = {
        'specialist_id': specialist_id,
        'business_id': business_id,
        'client_id': client_id,
        'date_from': date_from.isoformat() if date_from is not None else None,
        'date_to': date_to.isoformat() if date_to is not None else None,
    }
    cached = get_cached_analytics('visits_statistics', **cache_key)
    if cached:
        return VisitStatisticsResponse(**cached)
    stats = get_visit_statistics(
        db,
        specialist_id=specialist_id,
        business_id=business_id,
        client_id=client_id,
        date_from=date_from,
        date_to=date_to,
    )
    cache_analytics('visits_statistics', stats, ttl_seconds=300, **cache_key)
    return VisitStatisticsResponse(**stats)
@router.get("/staff-load", response_model=StaffLoadResponse,
            summary="How much of their working time the salon's masters are booked")
def get_staff_load(
    date_from: date = Query(..., description="First day, in the salon's time zone"),
    date_to: date = Query(..., description="Last day (inclusive), at most 92 days after date_from"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    """R10: schedule minus breaks is the working time; visits and chain items with buffers are the booked time."""
    from app.api.core.permissions import can_manage_employees, require_business_id
    from app.api.core.staff_load import staff_load
    from app.db.models.business import Business
    if not can_manage_employees(current_user) and not reports_business_id(db, current_user):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if date_to < date_from or (date_to - date_from).days > 92:
        raise HTTPException(status_code=422, detail=_("staff_load_period", locale))
    business_id = require_business_id(current_user, db, locale)
    timezone_name = db.get(Business, business_id).timezone or "UTC"
    return StaffLoadResponse(date_from=date_from, date_to=date_to, timezone=timezone_name,
                             masters=staff_load(db, business_id, timezone_name, date_from, date_to))


@router.get("/salons-summary", response_model=SalonsSummaryResponse,
            summary="Visits, revenue and new clients of every salon of the owner")
def get_salons_summary(
    date_from: Optional[date] = Query(None, description="First day, in each salon's time zone; default 29 days ago"),
    date_to: Optional[date] = Query(None, description="Last day (inclusive), at most 366 days after date_from"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    """R25 (I2): the owner's (or co-owner's) salons side by side; staff see only their own salon's reports."""
    from datetime import timedelta
    from app.api.core.clock import utcnow
    from app.api.core.owned_salons import salons_summary
    if current_user.role != "business_owner":
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    date_to = date_to or utcnow().date()
    date_from = date_from or date_to - timedelta(days=29)
    if date_to < date_from or (date_to - date_from).days > 366:
        raise HTTPException(status_code=422, detail=_("salons_summary_period", locale))
    return SalonsSummaryResponse(**salons_summary(db, current_user, date_from, date_to))


@router.get("/sources", response_model=SourceReportResponse,
            summary="Visits and revenue by source and the UTM of the booking link")
def get_source_report(
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    # revenue of the whole salon: owners and those who see finances
    _require_financials(current_user, db, locale)
    _, business_id = _scope(current_user, db)
    if business_id is None and current_user.role != "admin":
        return SourceReportResponse(rows=[])
    return SourceReportResponse(rows=source_report(db, business_id, date_from, date_to))


@router.get("/booking-funnel", response_model=BookingFunnelResponse,
            summary="Online booking page: opened, picked a service, a time, booked (R20)")
def get_booking_funnel(
    date_from: Optional[date] = Query(None, description="salon-local day"),
    date_to: Optional[date] = Query(None, description="salon-local day"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    # a salon-wide report, the same people as the source report
    _require_financials(current_user, db, locale)
    _, business_id = _scope(current_user, db)
    return BookingFunnelResponse(**booking_funnel.report(db, business_id, date_from, date_to))


@router.get("/financial/report", response_model=FinancialReportResponse)
def get_financial_report_endpoint(
    specialist_id: Optional[int] = Query(None),
    date_from: Optional[UtcDatetime] = Query(None),
    date_to: Optional[UtcDatetime] = Query(None),
    group_by: str = Query("month", pattern="^(day|week|month|year)$"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    _require_financials(current_user, db, locale)
    specialist_id, business_id = _scope(current_user, db, specialist_id)
    cache_key = {
        'specialist_id': specialist_id,
        'business_id': business_id,
        'date_from': date_from.isoformat() if date_from is not None else None,
        'date_to': date_to.isoformat() if date_to is not None else None,
        'group_by': group_by,
    }
    cached = get_cached_analytics('financial_report_v3', **cache_key)
    if cached:
        return FinancialReportResponse(**cached)
    report = get_financial_report(
        db,
        specialist_id=specialist_id,
        business_id=business_id,
        date_from=date_from,
        date_to=date_to,
        group_by=group_by,
    )
    result = FinancialReportResponse(**report)
    cache_analytics('financial_report_v3', result.model_dump(mode='json'), ttl_seconds=600, **cache_key)
    return result
@router.get("/services/popular", response_model=PopularServicesResponse)
def get_popular_services_endpoint(
    specialist_id: Optional[int] = Query(None),
    date_from: Optional[UtcDatetime] = Query(None),
    date_to: Optional[UtcDatetime] = Query(None),
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    _require_financials(current_user, db, locale)
    specialist_id, business_id = _scope(current_user, db, specialist_id)
    services = get_popular_services(
        db,
        specialist_id=specialist_id,
        business_id=business_id,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
    )
    return PopularServicesResponse(services=services)
@router.get("/clients/statistics", response_model=ClientStatisticsResponse)
def get_clients_statistics(
    owner_id: Optional[int] = Query(None),
    business_id: Optional[int] = Query(None),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    _require_financials(current_user, db, locale)
    user_business_id = get_user_business_id(current_user, db)
    if user_business_id:
        business_id = user_business_id
        owner_id = None  
    elif current_user.role != "admin":
        # no business of their own - only their own clients, never a business_id from the query
        owner_id = current_user.id
        business_id = None
    stats = get_client_statistics(db, owner_id=owner_id, business_id=business_id)
    return ClientStatisticsResponse(**stats)
@router.get("/payments/statistics", response_model=PaymentStatisticsResponse)
def get_payments_statistics(
    specialist_id: Optional[int] = Query(None),
    date_from: Optional[UtcDatetime] = Query(None),
    date_to: Optional[UtcDatetime] = Query(None),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    _require_financials(current_user, db, locale)
    specialist_id, business_id = _scope(current_user, db, specialist_id)
    stats = get_payment_statistics(
        db,
        specialist_id=specialist_id,
        business_id=business_id,
        date_from=date_from,
        date_to=date_to,
    )
    return PaymentStatisticsResponse(**stats)
@router.post("/reports/export", dependencies=[Depends(require_section("export"))])
@limiter.limit(EXPORT_LIMIT)
def export_report(
    request: Request,
    payload: ReportExportRequest,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    if payload.report_type in {'financial', 'services', 'clients'}:
        _require_financials(current_user, db, locale)
    payload.specialist_id, business_id = _scope(current_user, db, payload.specialist_id)
    export_data = []
    filename = ""
    sheet_name = ""
    if payload.report_type == "financial":
        report = get_financial_report(
            db,
            specialist_id=payload.specialist_id,
            business_id=business_id,
            date_from=payload.date_from,
            date_to=payload.date_to,
            group_by="month",
        )
        # One currency per row; strings keep exact cents even in spreadsheet cells.
        def currency_row(period, value):
            return {
                'Period': period,
                'Currency': value['currency'] if value['currency'] is not None else 'UNKNOWN',
                'Quoted Service Value': format(value['amount'], 'f') if value['amount'] is not None else None,
                'Average Quoted Price': format(value['average'], 'f') if value['average'] is not None else None,
                'Visit Count': value['count'],
                'Requires Review': value['requires_review'],
                'Value Basis': report['value_basis'],
            }
        export_data = [currency_row('TOTAL', value) for value in report['by_currency']]
        export_data.extend(currency_row(period['period'], value)
                           for period in report['revenue_by_period'] for value in period['by_currency'])
        filename = "financial_report"
        sheet_name = "Financial Report"
    elif payload.report_type == "visits":
        stats = get_visit_statistics(
            db,
            specialist_id=payload.specialist_id,
            business_id=business_id,
            date_from=payload.date_from,
            date_to=payload.date_to,
        )
        export_data = [
            {
                'Period': period['period'],
                'Visit Count': period['count'],
            }
            for period in stats['monthly_visits']
        ]
        export_data.insert(0, {
            'Period': 'TOTAL',
            'Visit Count': stats['total_visits'],
        })
        filename = "visits_report"
        sheet_name = "Visits Report"
    elif payload.report_type == "services":
        services = get_popular_services(
            db,
            specialist_id=payload.specialist_id,
            business_id=business_id,
            date_from=payload.date_from,
            date_to=payload.date_to,
            limit=50,
        )
        # one row per service and currency, exact cents as text like the financial export
        export_data = []
        for service in services:
            for value in service['by_currency'] or [None]:
                export_data.append({
                    'Service Name': service['service_name'],
                    'Currency': _export_currency(value),
                    'Visit Count': value['count'] if value else service['visit_count'],
                    'Total Revenue': _export_money(value['amount'] if value else None),
                    'Average Price': _export_money(value['average'] if value else None),
                    'Requires Review': value['requires_review'] if value else False,
                })
        filename = "services_report"
        sheet_name = "Services Report"
    elif payload.report_type == "clients":
        stats = get_client_statistics(
            db, owner_id=None if business_id else payload.specialist_id, business_id=business_id
        )
        export_data = [
            {
                'Client Name': row['client_name'],
                'Currency': _export_currency(group),
                'Total Spending': _export_money(row['amount']),
                'Visit Count': row['visit_count'],
                'Requires Review': row['requires_review'],
            }
            for group in stats['top_spenders_by_currency'] for row in group['clients']
        ]
        filename = "clients_report"
        sheet_name = "Clients Report"
    else:
        raise HTTPException(status_code=400, detail=_("invalid_report_type", locale))
    financial_columns = {
        'financial': ['Period', 'Currency', 'Quoted Service Value', 'Average Quoted Price',
                      'Visit Count', 'Requires Review', 'Value Basis'],
        'services': ['Service Name', 'Currency', 'Visit Count', 'Total Revenue', 'Average Price', 'Requires Review'],
        'clients': ['Client Name', 'Currency', 'Total Spending', 'Visit Count', 'Requires Review'],
    }.get(payload.report_type)
    if payload.format == "csv":
        return export_to_csv(export_data, filename=f"{filename}.csv", fieldnames=financial_columns)
    else:
        return export_to_excel(export_data, filename=f"{filename}.xlsx", sheet_name=sheet_name, fieldnames=financial_columns)
def _export_currency(value):
    # no priced visits -> blank, priced visits without a stored currency -> UNKNOWN
    if value is None:
        return None
    return value['currency'] if value['currency'] is not None else 'UNKNOWN'


def _export_money(amount):
    return format(amount, 'f') if amount is not None else None


@router.get("/retention/metrics", response_model=RetentionMetricsResponse)
def get_retention_metrics_endpoint(
    date_from: Optional[UtcDatetime] = Query(None),
    date_to: Optional[UtcDatetime] = Query(None),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    specialist_id, business_id = _scope(current_user, db)
    metrics = get_retention_metrics(db, business_id=business_id, specialist_id=specialist_id, date_from=date_from, date_to=date_to)
    return RetentionMetricsResponse(**metrics)
@router.get("/retention/cohorts", response_model=CohortTableResponse)
def get_cohorts_endpoint(
    date_from: Optional[UtcDatetime] = Query(None),
    date_to: Optional[UtcDatetime] = Query(None),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(reports_reader),
    locale: str = Depends(deps.get_locale),
):
    specialist_id, business_id = _scope(current_user, db)
    cohorts = get_client_cohorts(db, business_id=business_id, specialist_id=specialist_id, date_from=date_from, date_to=date_to)
    return CohortTableResponse(**cohorts)
@router.get("/trends", response_model=TrendsAnalysisResponse)
def get_trends_endpoint(
    metric: str = Query("revenue", pattern="^(revenue|clients|visits|average_check|load)$"),
    comparison_type: str = Query("MoM", pattern="^(MoM|WoW|YoY)$"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    if metric in {'revenue', 'average_check'}:
        _require_financials(current_user, db, locale)
    specialist_id, business_id = _scope(current_user, db)
    trends = get_trends_analysis(db, business_id=business_id, specialist_id=specialist_id, metric=metric, comparison_type=comparison_type)
    return TrendsAnalysisResponse(**trends)
@router.get("/forecast", response_model=ForecastResponse)
def get_forecast_endpoint(
    forecast_type: str = Query("revenue", pattern="^(revenue|visits)$"),
    periods: int = Query(1, ge=1, le=12),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(reports_reader),
    locale: str = Depends(deps.get_locale),
):
    if forecast_type == 'revenue':
        _require_financials(current_user, db, locale)
    specialist_id, business_id = _scope(current_user, db)
    forecast = get_forecast(db, business_id=business_id, specialist_id=specialist_id, forecast_type=forecast_type, periods=periods)
    return ForecastResponse(**forecast)
@router.get("/services-specialists", response_model=ServiceAndSpecialistAnalyticsResponse)
def get_service_and_specialist_analytics_endpoint(
    date_from: Optional[UtcDatetime] = Query(None),
    date_to: Optional[UtcDatetime] = Query(None),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(reports_reader),
    locale: str = Depends(deps.get_locale),
):
    _require_financials(current_user, db, locale)
    specialist_id, business_id = _scope(current_user, db)
    analytics = get_service_and_specialist_analytics(db, business_id=business_id, specialist_id=specialist_id, date_from=date_from, date_to=date_to
    )
    return ServiceAndSpecialistAnalyticsResponse(**analytics)
@router.get("/insights", response_model=SmartInsightsResponse)
def get_insights_endpoint(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(reports_reader),
    locale: str = Depends(deps.get_locale),
):
    _require_financials(current_user, db, locale)
    specialist_id, business_id = _scope(current_user, db)
    insights = get_smart_insights(db, business_id=business_id, specialist_id=specialist_id, locale=locale)
    return SmartInsightsResponse(insights=insights)
@router.get("/benchmarks", response_model=AnonymousBenchmarksResponse)
def get_benchmarks_endpoint(
    business_type: Optional[str] = Query(None, description="Filter by business type"),
    min_businesses: int = Query(10, ge=5, le=50),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(reports_reader),
    locale: str = Depends(deps.get_locale),
):
    _require_financials(current_user, db, locale)
    benchmarks = get_anonymous_benchmarks(db, business_type=business_type, min_businesses=min_businesses, locale=locale)
    return AnonymousBenchmarksResponse(**benchmarks)
