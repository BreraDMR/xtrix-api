from app.schemas.visit_price import (VisitPriceQuoteOut, VisitPriceChange, VisitLoyaltyPriceOut,
    VisitPriceCorrectionIn, VisitPriceCorrectionOut, VisitPriceCorrectionResultOut)
from app.api.core import visit_price_access, visit_price_quote, visit_reprice
from app.schemas.visit_settlement import (VisitSettlementEntryIn, VisitSettlementEntryOut,
    VisitSettlementEntryResultOut, VisitSettlementOut)
from app.api.private_routes import NoStoreRoute
from app.api.core import visit_settlement_guard
from datetime import datetime, timedelta, time
from typing import Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Path
from app.api.core.section_access import require_section, section_editor, staff_allows
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.api import deps
from app.api.core import attendance, audit_service, client_contacts
from app.schemas.datetimes import UtcDatetime
from app.api.core.i18n import _
from app.api.core.logger import get_logger
from app.api.core.notify import send_notifications
from app.api.core.pagination import MAX_PAGE, PaginationParams, PaginatedResponse
from app.api.core.permissions import can_view_financials
from app.api.core.soft_delete import hard_delete, restore_soft_deleted, soft_delete
from app.db.models.client import Client
from app.api.core.slot_search import find_staff_slot
from app.api.crud import crud_visit, crud_schedule
from app.api.core.visit_chain import ChainError
from app.db.models.service import Service
from app.db.models.user import User
from app.schemas.visit import VisitCreate, VisitDayCountOut, VisitOut, VisitUpdate
from app.schemas.visit_tip import VisitTipIn, VisitTipOut
from app.api.core.clock import utcnow
from app.api.middleware.rate_limit import limiter, EXPORT_LIMIT
router = APIRouter()
logger = get_logger("visits")


def _visit_response(visit, include_financials: bool):
    if include_financials:
        return visit.model_dump() if hasattr(visit, "model_dump") else visit
    # Copy the response, never the ORM fields: a later flush must keep its prices.
    result = VisitOut.model_validate(visit)
    return result.model_copy(update={
        "price": None,
        "payment_method": None,
        "tip_amount": None,
        "items": [item.model_copy(update={"price": None}) for item in result.items],
    })


def _chain_error(exc: ChainError, locale: str):
    status = 409 if exc.code in ("time_slot_taken", "resource_busy", "group_full") else 422
    raise HTTPException(
        status_code=status,
        detail={"code": exc.code, "message": _(exc.code, locale)},
    )


def _check_item_access(db, current_user, items, default_specialist_id, locale):
    from app.api.core.permissions import check_service_access, check_specialist_in_scope

    if items is None:
        return
    services = {
        service.id: service
        for service in db.query(Service)
        .filter(Service.id.in_({item.service_id for item in items}))
        .all()
    }
    for item in items:
        service = services.get(item.service_id)
        if not service or not check_service_access(db, current_user, service):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
        specialist_id = item.specialist_id or default_specialist_id
        if not check_specialist_in_scope(db, current_user, specialist_id):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))


def _visit_by_request(db: Session, business_id: Optional[int], key: Optional[str]):
    from app.db.models.visit import Visit
    if not business_id or not key:
        return None
    return db.query(Visit).filter(Visit.business_id == business_id, Visit.client_request_id == key).first()


@router.post("/", response_model=VisitOut)
def create_visit(
    visit: VisitCreate,
    request: Request,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.permissions import can_create_visits, check_client_access
    if not can_create_visits(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if visit.specialist_id is None or visit.specialist_id == 0:
        visit.specialist_id = current_user.id
    # check everything the body points at *before* any relation gets created below -
    # linking first used to make the access check pass for any client id
    from app.api.core.permissions import check_service_access, check_specialist_in_scope
    if not check_client_access(db, current_user, visit.client_id):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if not check_specialist_in_scope(db, current_user, visit.specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if visit.service_id:
        service = db.query(Service).filter(Service.id == visit.service_id).first()
        if not service or not check_service_access(db, current_user, service):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    _check_item_access(db, current_user, visit.items, visit.specialist_id, locale)
    business_id = current_user.business_id if hasattr(current_user, 'business_id') else None
    # XT-1169: the form sent this already and the answer got lost - give back that visit, not "time taken"
    done = _visit_by_request(db, business_id, visit.client_request_id)
    if done:
        return _visit_response(done, can_view_financials(current_user, db))
    specialist_id_for_links = current_user.id
    if current_user.role == "employee":
        from app.api.crud import crud_employee
        employee = crud_employee.get_employee_by_user_id(db, current_user.id)
        if employee:
            specialist_id_for_links = employee.business_owner_id
    if business_id:
        from app.db.models.client_business_relation import ClientBusinessRelation
        from app.db.models.client_specialist_relation import ClientSpecialistRelation
        existing_business_relation = db.query(ClientBusinessRelation).filter(
            ClientBusinessRelation.client_id == visit.client_id,
            ClientBusinessRelation.business_id == business_id
        ).first()
        if not existing_business_relation:
            business_relation = ClientBusinessRelation(
                client_id=visit.client_id,
                business_id=business_id
            )
            db.add(business_relation)
            db.flush()
        if current_user.role != "admin" and specialist_id_for_links:
            existing_spec_relation = db.query(ClientSpecialistRelation).filter(
                ClientSpecialistRelation.client_id == visit.client_id,
                ClientSpecialistRelation.specialist_id == specialist_id_for_links,
                ClientSpecialistRelation.business_id == business_id
            ).first()
            if not existing_spec_relation:
                specialist_relation = ClientSpecialistRelation(
                    client_id=visit.client_id,
                    specialist_id=specialist_id_for_links,
                    business_id=business_id
                )
                db.add(specialist_relation)
                db.flush()
        db.commit()
    used_products = visit.used_products if hasattr(visit, 'used_products') else None
    if used_products:
        from app.db.models.product import Product
        product_ids = {p.product_id for p in used_products}
        own = db.query(Product.id).filter(Product.id.in_(product_ids), Product.business_id == business_id).count()
        if not business_id or own != len(product_ids):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    try:
        result = crud_visit.create_visit(
            db,
            visit,
            business_id=business_id,
            actor=current_user,
            request_id=audit_service.request_id_for(request),
            notify_client=True,
        )
    except ChainError as exc:
        _chain_error(exc, locale)
    except IntegrityError:
        db.rollback()
        # two copies of the same submit raced; the other one made the visit
        done = _visit_by_request(db, business_id, visit.client_request_id)
        if not done:
            raise
        return _visit_response(done, can_view_financials(current_user, db))
    if business_id and used_products:
        from app.api.crud import crud_product_usage
        from app.schemas.product_usage import ProductUsageCreate
        for used_product in used_products:
            try:
                usage = ProductUsageCreate(
                    product_id=used_product.product_id,
                    quantity=used_product.quantity,
                    visit_id=result.id,
                    client_id=visit.client_id,
                    used_by_id=current_user.id,
                )
                crud_product_usage.create_product_usage(db, usage, business_id, auto_reduce_stock=True, source="visit")
                logger.info(f"Auto-usage: product {used_product.product_id}, quantity {used_product.quantity}, visit {result.id}")
            except Exception as e:
                logger.error(f"Failed to auto-usage product {used_product.product_id} for visit {result.id}: {e}")
    return _visit_response(result, can_view_financials(current_user, db))
VisitSortField = Literal["id", "date_start", "service_name", "client_name", "status", "price"]
VisitStatusFilter = Literal["planned", "completed", "cancelled", "in_progress", "no_show"]


def _visit_list_scope(db, current_user, specialist_id, client_id, date_from, date_to, locale):
    # who sees which visits - the list and the exports both go through here
    from app.api.core.permissions import check_client_access, check_specialist_in_scope, get_filtered_specialist_id
    if date_from is not None and date_to is not None and date_to < date_from:
        raise HTTPException(status_code=422, detail=_("date_range_invalid", locale))
    if current_user.role in ("admin", "business_owner"):
        if specialist_id is not None and not check_specialist_in_scope(db, current_user, specialist_id):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
        # an owner without a business is a solo worker: no column-wide list for them
        if specialist_id is None and current_user.role == "business_owner" and not current_user.business_id:
            specialist_id = current_user.id
    else:
        specialist_id = get_filtered_specialist_id(current_user)
    if client_id and not check_client_access(db, current_user, client_id):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return specialist_id, getattr(current_user, "business_id", None)


@router.get("/", response_model=PaginatedResponse[VisitOut])
def visits_list(
    client_id: Optional[int] = None,
    specialist_id: Optional[int] = None,
    date_from: Optional[UtcDatetime] = None,
    date_to: Optional[UtcDatetime] = None,
    q: Optional[str] = Query(None, max_length=200),
    status: Optional[VisitStatusFilter] = None,
    sort_by: VisitSortField = "id",
    sort_order: Literal["asc", "desc"] = "asc",
    page: int = Query(1, ge=1, le=MAX_PAGE),
    per_page: int = Query(20, ge=1, le=100),
    calendar_overlap: bool = Query(False, description="Calendar interval overlap; date_to is exclusive"),
    include_deleted: bool = Query(False, description="Include soft-deleted visits"),
    include_archived: bool = Query(False, description="Include archived visits"),
    unpaid: bool = Query(False, description="Only completed visits that are not fully paid (R2); "
                                            "needs the right to see money"),
    confirmed: Optional[bool] = Query(None, description="Only planned visits the client has (true) or has not "
                                                        "(false) confirmed by link or button - who to call (W40)"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    if calendar_overlap and (date_from is None or date_to is None or date_to <= date_from):
        raise HTTPException(status_code=422, detail=_("date_range_invalid", locale))
    specialist_id, business_id = _visit_list_scope(db, current_user, specialist_id, client_id,
                                                   date_from, date_to, locale)
    if current_user.role != "admin":
        include_deleted = False
        include_archived = False
    visit_ids = None
    if unpaid:
        if not can_view_financials(current_user, db):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
        from app.api.core import debts
        from app.api.core.permissions import get_user_business_id
        visit_ids = set(debts.visit_debts(db, get_user_business_id(current_user, db)))
    pagination = PaginationParams(page=page, per_page=per_page)
    visits, total = crud_visit.list_visits(
        db,
        visit_ids=visit_ids,
        client_confirmed=confirmed,
        client_id=client_id,
        specialist_id=specialist_id,
        business_id=business_id,  
        date_from=date_from,
        date_to=date_to,
        calendar_overlap=calendar_overlap,
        search=q,
        status=status,
        sort_by=sort_by,
        sort_order=sort_order,
        pagination=pagination,
        include_deleted=include_deleted,
        include_archived=include_archived,
    )
    include_financials = can_view_financials(current_user, db)
    localized_items = [_visit_response(v, include_financials) for v in visits]
    return PaginatedResponse.create(
        items=localized_items,
        total=total,
        page=page,
        per_page=per_page,
    )


# a month and a few days of the grid around it
DAY_COUNTS_MAX_DAYS = 62


@router.get("/day-counts", response_model=list[VisitDayCountOut],
            summary="Visits per salon day, for the calendar month view")
def visit_day_counts(
    date_from: UtcDatetime,
    date_to: UtcDatetime = Query(..., description="Exclusive"),
    specialist_id: Optional[int] = None,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    # Query(...) as the default skips UtcDatetime's own validator, so both ends are made naive UTC here
    from app.schemas.datetimes import to_naive_utc
    date_from, date_to = to_naive_utc(date_from), to_naive_utc(date_to)
    if date_to <= date_from or date_to - date_from > timedelta(days=DAY_COUNTS_MAX_DAYS):
        raise HTTPException(status_code=422, detail=_("date_range_invalid", locale))
    # who sees whose visits - exactly as in the list
    specialist_id, business_id = _visit_list_scope(db, current_user, specialist_id, None, date_from, date_to, locale)
    from app.api.core.availability import salon_zone
    from app.db.models.business import Business
    zone_name = db.query(Business.timezone).filter(Business.id == business_id).scalar() if business_id else None
    zone = salon_zone(zone_name or "UTC").key
    rows = crud_visit.count_visits_by_day(db, business_id=business_id, specialist_id=specialist_id,
                                          date_from=date_from, date_to=date_to, zone=zone)
    return [VisitDayCountOut(day=day, count=count) for day, count in rows]


@router.get("/next_slot")
def next_available_slot(
    specialist_id: int,
    service_id: Optional[int] = None,
    duration_minutes: Optional[int] = Query(None, ge=1, le=1440),
    work_start: Optional[str] = None,
    work_end: Optional[str] = None,
    break_start: Optional[str] = None,
    break_end: Optional[str] = None,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    if current_user.role != "admin" and specialist_id != current_user.id:
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    from app.api.core.permissions import check_service_access, check_specialist_in_scope
    from app.schemas.datetimes import utc_iso
    if not check_specialist_in_scope(db, current_user, specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    service = db.get(Service, service_id) if service_id else None
    if service_id and (service is None or not check_service_access(db, current_user, service)):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    minutes = duration_minutes or (service.duration_minutes if service else None) or 60
    try:
        start = _parse_time(work_start) if work_start else None
        end = _parse_time(work_end) if work_end else None
        if (start and end and start >= end) or bool(break_start) != bool(break_end):
            raise ValueError("invalid time range")
        breaks = _build_breaks(break_start, break_end)
        if any(left >= right for left, right in breaks or []):
            raise ValueError("invalid break")
    except ValueError:
        raise HTTPException(status_code=422, detail=_("invalid_time_range", locale))
    slot = find_staff_slot(db, specialist_id, service=service, duration_minutes=minutes,
                          now=utcnow(), work_start=start, work_end=end, breaks=breaks)
    if not slot:
        raise HTTPException(status_code=404, detail=_("no_slot", locale))
    return {"next_slot": utc_iso(slot)}
@router.get("/reminders")
def visits_for_reminders(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    include_financials = can_view_financials(current_user, db)
    return [_visit_response(v, include_financials) for v in _due_visits(db, current_user)]

def _due_visits(db, current_user):
    now = utcnow()
    horizon = now + timedelta(hours=24)
    visits, _total = crud_visit.list_visits(
        db,
        specialist_id=None if current_user.role == "admin" else current_user.id,
        include_deleted=False,
        include_archived=False,
    )
    due = [
        v
        for v in visits
        if v.date_start >= now and v.date_start <= horizon and v.status == "planned"
    ]
    return due
@router.post("/reminders/send", dependencies=[Depends(section_editor("visits"))])
def send_reminders(
    channel: str = "log",
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core import notification_preferences
    due = _due_visits(db, current_user)
    if channel != "log":
        # same gate as the outbox: SMS/WhatsApp are off here, email needs a provider
        if channel not in notification_preferences.SUPPORTED_CHANNELS:
            raise HTTPException(status_code=409, detail=_("notification_channel_unavailable", locale))
        if not notification_preferences.channel_ready(channel):
            raise HTTPException(status_code=409, detail=_("notification_provider_not_ready", locale))
        # and each salon's own switch - an admin call must not mail clients of a salon that said no
        allowed = {}
        for business_id in {v.business_id for v in due}:
            allowed[business_id] = notification_preferences.enabled_channel(db, business_id) == channel if business_id else False
        due = [v for v in due if allowed.get(v.business_id)]
    client_ids = {v.client_id for v in due}
    contacts = {}
    if client_ids:
        clients = db.query(Client).filter(Client.id.in_(client_ids)).all()
        contacts = {
            c.id: {"email": client_contacts.notify_email(c), "phone": client_contacts.notify_phone(c),
                   "language": c.language, "name": c.full_name}
            for c in clients
        }
    sent = send_notifications(due, channel=channel, contacts=contacts)
    return {"sent": sent, "channel": channel, "message": _("reminders_sent", locale)}
def _parse_time(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))
def _build_breaks(start: Optional[str], end: Optional[str]):
    if start and end:
        return [( _parse_time(start), _parse_time(end))]
    return []
def _export_rows(visits, include_financials: bool) -> list:
    # through VisitOut either way: the names (client, master) live on the relations, not the visit's columns
    return [_visit_response(VisitOut.model_validate(v), include_financials) for v in visits]


def _export_visits(db, current_user, locale, *, client_id, specialist_id, date_from, date_to, **filters):
    # same rows as GET /visits/ with the same filters, just every page at once
    specialist_id, business_id = _visit_list_scope(db, current_user, specialist_id, client_id,
                                                   date_from, date_to, locale)
    visits, _total = crud_visit.list_visits(
        db, client_id=client_id, specialist_id=specialist_id, business_id=business_id,
        date_from=date_from, date_to=date_to, include_deleted=False, include_archived=False, **filters,
    )
    return visits
@router.get("/export/csv", dependencies=[Depends(require_section("export"))])
@limiter.limit(EXPORT_LIMIT)
def export_visits_csv(
    request: Request,
    client_id: Optional[int] = None,
    specialist_id: Optional[int] = None,
    date_from: Optional[UtcDatetime] = None,
    date_to: Optional[UtcDatetime] = None,
    q: Optional[str] = Query(None, max_length=200),
    status: Optional[VisitStatusFilter] = None,
    sort_by: VisitSortField = "id",
    sort_order: Literal["asc", "desc"] = "asc",
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.export import export_to_csv, prepare_visit_export_data
    visits = _export_visits(db, current_user, locale, client_id=client_id, specialist_id=specialist_id,
                            date_from=date_from, date_to=date_to, search=q, status=status,
                            sort_by=sort_by, sort_order=sort_order)
    include_financials = can_view_financials(current_user, db)
    export_data = prepare_visit_export_data(_export_rows(visits, include_financials))
    return export_to_csv(export_data, filename="visits_export.csv")
@router.get("/export/excel", dependencies=[Depends(require_section("export"))])
@limiter.limit(EXPORT_LIMIT)
def export_visits_excel(
    request: Request,
    client_id: Optional[int] = None,
    specialist_id: Optional[int] = None,
    date_from: Optional[UtcDatetime] = None,
    date_to: Optional[UtcDatetime] = None,
    q: Optional[str] = Query(None, max_length=200),
    status: Optional[VisitStatusFilter] = None,
    sort_by: VisitSortField = "id",
    sort_order: Literal["asc", "desc"] = "asc",
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.export import export_to_excel, prepare_visit_export_data
    visits = _export_visits(db, current_user, locale, client_id=client_id, specialist_id=specialist_id,
                            date_from=date_from, date_to=date_to, search=q, status=status,
                            sort_by=sort_by, sort_order=sort_order)
    include_financials = can_view_financials(current_user, db)
    export_data = prepare_visit_export_data(_export_rows(visits, include_financials))
    return export_to_excel(export_data, filename="visits_export.xlsx", sheet_name="Visits")

@router.get("/{visit_id}", response_model=VisitOut)
def get_visit(
    visit_id: int,
    include_deleted: bool = Query(False, description="Include soft-deleted visit"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = current_user.business_id if hasattr(current_user, 'business_id') else None
    if current_user.role != "admin":
        include_deleted = False
    visit = crud_visit.get_visit(db, visit_id, include_deleted=include_deleted, business_id=business_id)
    if not visit:
        raise HTTPException(status_code=404, detail=_("visit_not_found", locale))
    from app.api.core.permissions import check_visit_access
    if not check_visit_access(db, current_user, visit):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return _visit_response(visit, can_view_financials(current_user, db))
@router.put("/{visit_id}", response_model=VisitOut, responses={
    409: {"description": "A recorded settlement or pending payment blocks quote changes; busy bookings can be retried."},
})
def update_visit(
    visit_id: int,
    payload: VisitUpdate,
    request: Request,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = current_user.business_id if hasattr(current_user, 'business_id') else None
    visit = crud_visit.get_visit(db, visit_id, business_id=business_id)
    if not visit:
        raise HTTPException(status_code=404, detail=_("visit_not_found", locale))
    from app.api.core.permissions import check_visit_access
    if not check_visit_access(db, current_user, visit):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    # here and not on the route: the assistant calls this function directly
    if not staff_allows(db, current_user, "visits", "edit"):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if payload.service_id:
        from app.api.core.permissions import check_service_access
        service = db.query(Service).filter(Service.id == payload.service_id).first()
        if not service or not check_service_access(db, current_user, service):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    _check_item_access(db, current_user, payload.items, visit.specialist_id, locale)
    if payload.client_id is not None and payload.client_id != visit.client_id:
        # the questionnaire, bonuses, payments and letters of this visit belong to its client
        raise HTTPException(status_code=409, detail={"code": "visit_client_fixed", "message": _("visit_client_fixed", locale)})
    if payload.specialist_id and payload.specialist_id != visit.specialist_id:
        from app.api.core.permissions import check_specialist_in_scope
        if not check_specialist_in_scope(db, current_user, payload.specialist_id):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    touches_attendance = payload.late_cancel is not None or (
        payload.status is not None and payload.status != visit.status
        and "no_show" in (payload.status, visit.status))
    if touches_attendance:
        # marking or undoing a no-show / late cancel counts against the client, so it needs
        # the same right as booking visits
        from app.api.core.permissions import can_create_visits
        if not can_create_visits(current_user, db):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    old_status = visit.status
    old_start = visit.date_start
    old_service_id = visit.service_id
    old_specialist_id = visit.specialist_id
    old_business_id = visit.business_id
    try:
        result = crud_visit.update_visit(
            db,
            visit,
            payload,
            actor=current_user,
            request_id=audit_service.request_id_for(request),
            notify_client=True,
        )
    except visit_settlement_guard.VisitPriceChangeBlocked as exc:
        raise HTTPException(status_code=409, detail={"code": exc.reason, "message": _(exc.reason, locale)}) from None
    except (visit_settlement_guard.SettlementBusy, visit_settlement_guard.DirtySettlementState):
        raise HTTPException(status_code=409, detail={"code": "visit_price_retry", "message": _("visit_price_retry", locale)}) from None
    except visit_settlement_guard.SettlementTargetUnavailable:
        raise HTTPException(status_code=404, detail=_("visit_not_found", locale)) from None
    except crud_visit.CompletedVisitPaymentRequired:
        raise HTTPException(status_code=400, detail=_("payment_method_required_for_completed_visits", locale)) from None
    except attendance.AttendanceError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": _(exc.code, locale)}) from None
    except ChainError as exc:
        _chain_error(exc, locale)
    old_status, old_start, old_service_id, old_specialist_id, old_business_id = getattr(
        result, '_updated_from', (old_status, old_start, old_service_id, old_specialist_id, old_business_id))
    if old_status != 'completed' and result.status == 'completed':
        try:
            from app.api.core.loyalty_logic import award_bonus_for_visit
            award_bonus_for_visit(db, result)
        except Exception as e:
            from app.api.core.cashback_wallets import CashbackError
            from app.api.core.logger import logger
            db.rollback()
            logger.error(f"Error awarding loyalty bonus for visit {result.id}: {e}")
            result.loyalty_warning = _("visit_loyalty_review_required", locale)
            if isinstance(e, CashbackError):
                result.loyalty_warning += " " + _(e.reason, locale)
        try:
            # I6b: a referred client's first completed visit pays whoever brought them
            from app.api.core import referrals
            referrals.reward_on_completion(db, result)
        except Exception as e:
            from app.api.core.logger import logger
            db.rollback()
            logger.error(f"Error paying the referral reward for visit {result.id}: {e}")
    released = getattr(result, '_released_slots', ())
    if released:
        try:
            from app.api.core import released_slots
            from app.db.models.business import Business
            business = db.get(Business, old_business_id) if old_business_id else None
            if business is not None and business.deleted_at is None:
                released_slots.match_quietly(db,business,released)
        except Exception as exc:
            db.rollback()
            logger.warning('Post-visit slot matching failed for visit_id=%s: %s',result.id,type(exc).__name__)
    return _visit_response(result, can_view_financials(current_user, db))
def _audit_visit_lifecycle(db, visit, action, actor, request):
    # Joins the caller's transaction; the delete/restore commit below saves both together.
    audit_service.record_event(
        db,
        action=action,
        entity_type="visit",
        entity_id=visit.id,
        business_id=visit.business_id,
        owner_user_id=visit.specialist_id if visit.business_id is None else None,
        changes={
            "status": visit.status,
            "date_start": visit.date_start,
            "date_end": visit.date_end,
            "service_id": visit.service_id,
            "specialist_id": visit.specialist_id,
        },
        actor=actor,
        request_id=audit_service.request_id_for(request),
    )


@router.delete("/{visit_id}", dependencies=[Depends(section_editor("visits"))])
def delete_visit(
    visit_id: int,
    request: Request,
    hard_delete_flag: bool = Query(False, description="Permanently delete (admin only)", alias="hard_delete"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    visit = crud_visit.get_visit(db, visit_id)
    if not visit:
        raise HTTPException(status_code=404, detail=_("visit_not_found", locale))
    from app.api.core.permissions import check_visit_access
    if not check_visit_access(db, current_user, visit):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    from uuid import uuid4
    from app.api.core import released_slots
    from app.api.core.released_slot_queue import enqueue_slots
    old_business_id = visit.business_id
    # every segment of the chain, not only the first service; a cancelled visit already gave its slots back
    released = released_slots.changed_slots(released_slots.visit_slots(visit), (), visit.status, 'cancelled')
    if released:
        # saved in the same commit as the delete below, so an outage can't lose the freed slots
        enqueue_slots(db, old_business_id, released, event_key=f'visit:{visit.id}:deleted:{uuid4().hex}')
    _audit_visit_lifecycle(db, visit, "visit.deleted", current_user, request)
    if hard_delete_flag and current_user.role == "admin":
        hard_delete(db, visit)
        message = "Visit permanently deleted"
    else:
        soft_delete(db, visit)
        message = "Visit deleted (soft delete)"
    if released:
        from app.db.models.business import Business
        business = db.get(Business, old_business_id) if old_business_id else None
        released_slots.match_quietly(db, business, released)
    return {"message": message}
@router.post("/{visit_id}/restore", dependencies=[Depends(section_editor("visits"))])
def restore_visit(
    visit_id: int,
    request: Request,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    visit = crud_visit.get_visit(db, visit_id, include_deleted=True)
    if not visit:
        raise HTTPException(status_code=404, detail=_("visit_not_found", locale))
    from app.api.core.permissions import check_visit_access
    if not check_visit_access(db, current_user, visit):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    from app.api.core.crm_metering import enforce_visit_quota
    enforce_visit_quota(db, visit.business_id, visit.specialist_id, visit.date_start, visit.status, exclude_id=visit.id)
    from app.api.core import visit_restore
    try:
        # queued work for this delete is dropped in the same commit as the restore
        visit_restore.reclaim_slots(db, visit)
    except visit_restore.SlotOffered:
        db.rollback()
        raise HTTPException(status_code=409, detail={
            "code": "visit_restore_slot_offered", "message": _("visit_restore_slot_offered", locale)}) from None
    if visit.deleted_at is not None:
        # restoring an already active visit is a no-op and shouldn't add a journal row
        _audit_visit_lifecycle(db, visit, "visit.restored", current_user, request)
    restore_soft_deleted(db, visit)
    return {"message": "Visit restored successfully"}



price_router = APIRouter(route_class=NoStoreRoute)


def _price_target(db, current_user, visit_id, locale, write=False):
    from app.api.core.permissions import check_visit_access
    visit = crud_visit.get_visit(db, visit_id, business_id=current_user.business_id)
    if visit is None:
        raise HTTPException(404, detail=_("visit_not_found", locale))
    if not check_visit_access(db, current_user, visit) or not can_view_financials(current_user, db):
        raise HTTPException(403, detail=_("not_allowed", locale))
    if write and not (staff_allows(db, current_user, "visits", "edit") or staff_allows(db, current_user, "money", "edit")):
        # "view only" reads the amounts; an accountant keeps the money without editing visits
        raise HTTPException(403, detail=_("not_allowed", locale))
    return visit


@price_router.get('/{visit_id}/price', response_model=VisitPriceQuoteOut,
                  summary='Read the stored quote and its optimistic fingerprint')
@limiter.limit('60/minute')
def read_visit_price(request: Request, visit_id: int = Path(gt=0),
                     db: Session = Depends(deps.get_db),
                     current_user: User = Depends(deps.role_required('admin', 'business_owner', 'specialist', 'employee')),
                     locale: str = Depends(deps.get_locale)) -> VisitPriceQuoteOut:
    target = _price_target(db, current_user, visit_id, locale)
    state = visit_price_access.read_stored_price(db, target)
    if state is None:
        raise HTTPException(404, detail=_("visit_not_found", locale))
    return VisitPriceQuoteOut.model_validate(visit_price_quote.project_price(state))


@price_router.put('/{visit_id}/price', response_model=VisitPriceQuoteOut,
                  summary='Replace an unsettled quote with explicit item prices and currency',
                  responses={409: {'description': 'The quote changed, a payment is pending, or a separate settlement correction is required.'}})
@limiter.limit('10/minute')
def write_visit_price(request: Request, payload: VisitPriceChange, visit_id: int = Path(gt=0),
                      db: Session = Depends(deps.get_db),
                      current_user: User = Depends(deps.role_required('admin', 'business_owner', 'specialist', 'employee')),
                      locale: str = Depends(deps.get_locale)) -> VisitPriceQuoteOut:
    target = _price_target(db, current_user, visit_id, locale, write=True)
    try:
        result = visit_reprice.reprice_visit(db, target, payload, actor=current_user,
                                            request_id=audit_service.request_id_for(request))
        response = VisitPriceQuoteOut.model_validate(result)
        db.commit()
    except visit_reprice.QuoteChanged:
        db.rollback()
        raise HTTPException(409, detail={'code': 'visit_price_quote_changed',
                                        'message': _('visit_price_quote_changed', locale)}) from None
    except visit_reprice.QuoteItemsInvalid:
        db.rollback()
        raise HTTPException(422, detail={'code': 'visit_price_items_invalid',
                                        'message': _('visit_price_items_invalid', locale)}) from None
    except visit_settlement_guard.VisitPriceChangeBlocked as exc:
        db.rollback()
        raise HTTPException(409, detail={'code': exc.reason, 'message': _(exc.reason, locale)}) from None
    except (visit_settlement_guard.SettlementBusy, visit_settlement_guard.DirtySettlementState):
        db.rollback()
        raise HTTPException(409, detail={'code': 'visit_price_retry', 'message': _('visit_price_retry', locale)}) from None
    except visit_settlement_guard.SettlementTargetUnavailable:
        db.rollback()
        raise HTTPException(404, detail=_('visit_not_found', locale)) from None
    except Exception:
        db.rollback()
        raise
    try:
        from app.api.core.redis_client import invalidate_visit
        invalidate_visit(response.visit_id)
    except Exception as exc:
        logger.warning('Post-reprice cache refresh failed for visit_id=%s: %s', response.visit_id, type(exc).__name__)
    return response


def _correction_error(code, locale, status=409):
    return HTTPException(status, detail={'code': code, 'message': _(code, locale)})


@price_router.post('/{visit_id}/price-corrections', response_model=VisitPriceCorrectionResultOut,
                   summary='Correct the quote of a visit that already has payments or bonuses',
                   description='The old payments stay in their own currency. Retrying with the same '
                               'idempotency_key and body returns the saved correction.',
                   responses={409: {'description': 'Nothing to correct, quote changed, payment pending, or key reused.'}})
@limiter.limit('10/minute')
def correct_visit_price(request: Request, payload: VisitPriceCorrectionIn, visit_id: int = Path(gt=0),
                        db: Session = Depends(deps.get_db),
                        current_user: User = Depends(deps.role_required('admin', 'business_owner', 'specialist', 'employee')),
                        locale: str = Depends(deps.get_locale)) -> VisitPriceCorrectionResultOut:
    from app.api.core import visit_price_correction as corrections
    target = _price_target(db, current_user, visit_id, locale, write=True)
    try:
        result = corrections.correct_visit_price(db, target, payload, actor=current_user,
                                                 request_id=audit_service.request_id_for(request))
        response = VisitPriceCorrectionResultOut(
            correction=VisitPriceCorrectionOut.model_validate(result.correction),
            quote=VisitPriceQuoteOut.model_validate(result.quote), replayed=result.replayed)
        if result.replayed:
            db.rollback()
        else:
            db.commit()
    except visit_reprice.QuoteChanged:
        db.rollback()
        raise _correction_error('visit_price_quote_changed', locale) from None
    except visit_reprice.QuoteItemsInvalid:
        db.rollback()
        raise _correction_error('visit_price_items_invalid', locale, 422) from None
    except corrections.CorrectionNotNeeded:
        db.rollback()
        raise _correction_error('visit_price_correction_not_needed', locale) from None
    except corrections.CorrectionUnchanged:
        db.rollback()
        raise _correction_error('visit_price_correction_unchanged', locale) from None
    except corrections.CorrectionKeyConflict:
        db.rollback()
        raise _correction_error('visit_price_correction_key_conflict', locale) from None
    except corrections.CorrectionUnavailable:
        db.rollback()
        raise _correction_error('visit_price_correction_unavailable', locale) from None
    except visit_settlement_guard.VisitPriceChangeBlocked as exc:
        db.rollback()
        raise _correction_error(exc.reason, locale) from None
    except (visit_settlement_guard.SettlementBusy, visit_settlement_guard.DirtySettlementState):
        db.rollback()
        raise _correction_error('visit_price_retry', locale) from None
    except visit_settlement_guard.SettlementTargetUnavailable:
        db.rollback()
        raise HTTPException(404, detail=_('visit_not_found', locale)) from None
    except Exception:
        db.rollback()
        raise
    if not response.replayed:
        try:
            from app.api.core.redis_client import invalidate_visit
            invalidate_visit(visit_id)
        except Exception as exc:
            logger.warning('Post-correction cache refresh failed for visit_id=%s: %s', visit_id, type(exc).__name__)
    return response


@price_router.get('/{visit_id}/price-corrections', response_model=list[VisitPriceCorrectionOut],
                  summary='Price corrections of one visit, oldest first')
@limiter.limit('60/minute')
def list_visit_price_corrections(request: Request, visit_id: int = Path(gt=0),
                                 db: Session = Depends(deps.get_db),
                                 current_user: User = Depends(deps.role_required('admin', 'business_owner', 'specialist', 'employee')),
                                 locale: str = Depends(deps.get_locale)) -> list[VisitPriceCorrectionOut]:
    from app.api.core import visit_price_correction as corrections
    target = _price_target(db, current_user, visit_id, locale)
    return [VisitPriceCorrectionOut.model_validate(row) for row in corrections.list_corrections(db, target)]


@price_router.post('/{visit_id}/settlement-entries', response_model=VisitSettlementEntryResultOut,
                   summary='Record an explicit charge, or a manual receipt/refund with its exact amount',
                   description='The amount must be in the currency of the current visit price. Retrying with '
                               'the same idempotency_key and body returns the saved entry.',
                   responses={409: {'description': 'Currency differs or is unknown, the key was reused, or the visit is busy.'}})
@limiter.limit('10/minute')
def record_visit_settlement_entry(request: Request, payload: VisitSettlementEntryIn, visit_id: int = Path(gt=0),
                                  db: Session = Depends(deps.get_db),
                                  current_user: User = Depends(deps.role_required('admin', 'business_owner', 'specialist', 'employee')),
                                  locale: str = Depends(deps.get_locale)) -> VisitSettlementEntryResultOut:
    from app.api.core import visit_settlement_entries as entries
    target = _price_target(db, current_user, visit_id, locale, write=True)
    try:
        result = entries.record_entry(db, target, payload, actor=current_user,
                                      request_id=audit_service.request_id_for(request))
        response = VisitSettlementEntryResultOut(entry=VisitSettlementEntryOut.model_validate(result.entry),
                                                 replayed=result.replayed)
        if result.replayed:
            db.rollback()
        else:
            db.commit()
    except entries.EntryKeyConflict:
        db.rollback()
        raise _correction_error('visit_settlement_entry_key_conflict', locale) from None
    except entries.EntryCurrencyMismatch:
        db.rollback()
        raise _correction_error('visit_settlement_currency_mismatch', locale) from None
    except entries.EntryCurrencyUnknown:
        db.rollback()
        raise _correction_error('visit_settlement_currency_unknown', locale) from None
    except entries.EntryUnavailable:
        db.rollback()
        raise _correction_error('visit_settlement_unavailable', locale) from None
    except visit_settlement_guard.VisitPriceChangeBlocked as exc:
        db.rollback()
        raise _correction_error(exc.reason, locale) from None
    except (visit_settlement_guard.SettlementBusy, visit_settlement_guard.DirtySettlementState):
        db.rollback()
        raise _correction_error('visit_price_retry', locale) from None
    except visit_settlement_guard.SettlementTargetUnavailable:
        db.rollback()
        raise HTTPException(404, detail=_('visit_not_found', locale)) from None
    except Exception:
        db.rollback()
        raise
    return response


@price_router.get('/{visit_id}/settlement-entries', response_model=list[VisitSettlementEntryOut],
                  summary='Charges and manual receipts/refunds of one visit, oldest first')
@limiter.limit('60/minute')
def list_visit_settlement_entries(request: Request, visit_id: int = Path(gt=0),
                                  db: Session = Depends(deps.get_db),
                                  current_user: User = Depends(deps.role_required('admin', 'business_owner', 'specialist', 'employee')),
                                  locale: str = Depends(deps.get_locale)) -> list[VisitSettlementEntryOut]:
    from app.api.core import visit_settlement_entries as entries
    target = _price_target(db, current_user, visit_id, locale)
    return [VisitSettlementEntryOut.model_validate(row) for row in entries.list_entries(db, target)]


@price_router.get('/{visit_id}/settlement', response_model=VisitSettlementOut,
                  summary='What was paid and what is still owed on one visit, in its own currency',
                  description='outstanding/overpayment are null with outstanding_reason when any amount is '
                              'unknown, a checkout is in flight, or money sits in a replaced currency.')
@limiter.limit('60/minute')
def read_visit_settlement(request: Request, visit_id: int = Path(gt=0),
                          db: Session = Depends(deps.get_db),
                          current_user: User = Depends(deps.role_required('admin', 'business_owner', 'specialist', 'employee')),
                          locale: str = Depends(deps.get_locale)) -> VisitSettlementOut:
    from dataclasses import asdict
    from app.api.core.visit_settlement_projection import SettlementScope, read_settlement
    target = _price_target(db, current_user, visit_id, locale)
    if target.business_id is None:
        # visits outside a business have no settlement to read
        raise HTTPException(404, detail=_("visit_not_found", locale))
    facts = read_settlement(db, SettlementScope(target.id, target.business_id, target.client_id, target.specialist_id))
    if facts is None:
        raise HTTPException(404, detail=_("visit_not_found", locale))
    response = VisitSettlementOut.model_validate(asdict(facts))
    if facts.outstanding is None:
        response.message = _("visit_settlement_balance_review", locale)
    return response


@price_router.get('/{visit_id}/loyalty-price', response_model=VisitLoyaltyPriceOut,
                  summary='Read the saved service price after recorded bonus deductions')
@limiter.limit('60/minute')
def read_visit_loyalty_price(request: Request, visit_id: int = Path(gt=0),
                             db: Session = Depends(deps.get_db),
                             current_user: User = Depends(deps.role_required('admin', 'business_owner', 'specialist', 'employee')),
                             locale: str = Depends(deps.get_locale)) -> VisitLoyaltyPriceOut:
    from app.api.core.loyalty_price_projection import read_loyalty_price
    target = _price_target(db, current_user, visit_id, locale)
    result = read_loyalty_price(db, target)
    if result is None:
        raise HTTPException(404, detail=_("visit_not_found", locale))
    response = VisitLoyaltyPriceOut.model_validate(result)
    if result.requires_review:
        response.message = _("loyalty_payment_history_review", locale)
    return response


def _tip_out(visit):
    return VisitTipOut(visit_id=visit.id, currency=visit.currency_snapshot,
                       amount=None if visit.tip_amount is None else float(visit.tip_amount))


@price_router.get('/{visit_id}/tip', response_model=VisitTipOut, summary="The visit's tip (F1.1)")
@limiter.limit('60/minute')
def read_visit_tip(request: Request, visit_id: int = Path(gt=0), db: Session = Depends(deps.get_db),
                   current_user: User = Depends(deps.role_required('admin', 'business_owner', 'specialist', 'employee')),
                   locale: str = Depends(deps.get_locale)):
    return _tip_out(_price_target(db, current_user, visit_id, locale))


@price_router.put('/{visit_id}/tip', response_model=VisitTipOut, summary="Record or remove the visit's tip (F1.1)",
                  responses={409: {'description': "Tips are off in the salon's payroll settings, or the visit has no currency."}})
@limiter.limit('30/minute')
def write_visit_tip(request: Request, payload: VisitTipIn, visit_id: int = Path(gt=0),
                    db: Session = Depends(deps.get_db),
                    current_user: User = Depends(deps.role_required('admin', 'business_owner', 'specialist', 'employee')),
                    locale: str = Depends(deps.get_locale)):
    from decimal import Decimal
    from app.db.models.business import Business
    from app.db.models.visit import Visit
    target = _price_target(db, current_user, visit_id, locale, write=True)
    salon = db.get(Business, target.business_id) if target.business_id else None
    if salon is None or not salon.tips_enabled:
        raise _correction_error('tips_disabled', locale)
    visit = db.query(Visit).filter(Visit.id == target.id).populate_existing().with_for_update().one()
    value = None if payload.amount is None else Decimal(str(payload.amount)).quantize(Decimal('.01'))
    if value is not None and visit.currency_snapshot is None:
        raise _correction_error('tip_currency_unknown', locale)
    visit.tip_amount = value
    audit_service.record_event(db, action='visit.tip_changed', entity_type='visit', entity_id=visit.id,
                               business_id=visit.business_id, actor=current_user,
                               changes={'tip_amount': value, 'currency': visit.currency_snapshot},
                               request_id=audit_service.request_id_for(request))
    db.commit()
    return _tip_out(visit)


router.include_router(price_router)
