from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from app.api import deps
from app.api.core.i18n import _
from app.api.core.pagination import MAX_PAGE, PaginationParams, PaginatedResponse
from app.api.core.soft_delete import hard_delete, restore_soft_deleted, soft_delete
from app.api.crud import crud_service
from app.db.models.service import Service
from app.db.models.user import User
from app.schemas.service import ServiceCreate, ServiceOut, ServiceUpdate
from app.schemas.service_material import ServiceMaterialOut, ServiceMaterialsIn
from app.api.middleware.rate_limit import limiter, EXPORT_LIMIT
from app.api.core.permissions import get_user_business_id, owner_staff_clause
from app.api.core import features


def _check_seats(db: Session, business_id: Optional[int], capacity: Optional[int], locale: str) -> None:
    """More than one seat makes a group class (H5) - only while the salon has them on."""
    if business_id and capacity is not None and capacity > 1:
        features.ensure_enabled(db, business_id, "group_classes", locale)
router = APIRouter()
def _service_out(service: Service) -> dict:
    """Service as a dict plus everyone who provides it (the linked specialists, or the owner of the service)."""
    data = service.model_dump() if hasattr(service, 'model_dump') else service.__dict__.copy()
    people = [ss.specialist for ss in (getattr(service, 'service_specialists', None) or []) if ss.specialist]
    if not people and getattr(service, 'specialist', None):
        people = [service.specialist]
    data['specialist_ids'] = [p.id for p in people] or [service.specialist_id]
    data['specialists'] = [{'id': p.id, 'full_name': p.full_name, 'email': p.email, 'phone': p.phone} for p in people]
    owner = getattr(service, 'specialist', None)
    data['specialist'] = {'id': owner.id, 'full_name': owner.full_name} if owner else None
    return data
def _may_change(db: Session, user: User, service: Service) -> bool:
    """The salon's own service and the right to manage services: seeing one is not enough to change its price."""
    from app.api.core.permissions import can_manage_services, check_service_access
    return check_service_access(db, user, service) and can_manage_services(user, db)
def _check_specialists(db: Session, user: User, specialist_ids, locale: str) -> None:
    # owners used to be able to put any user on the platform down as the specialist
    from app.api.core.permissions import check_specialist_in_scope
    for sid in specialist_ids:
        if sid and not check_specialist_in_scope(db, user, sid):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
@router.post("/", response_model=ServiceOut)
def create_service(
    service: ServiceCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.permissions import can_manage_services
    if not can_manage_services(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if service.specialist_id is None or service.specialist_id == 0:
        service.specialist_id = current_user.id
    _check_specialists(db, current_user, [service.specialist_id] + (service.specialist_ids or []), locale)
    business_id = current_user.business_id if hasattr(current_user, 'business_id') else None
    _check_seats(db, get_user_business_id(current_user, db), service.capacity, locale)
    result = crud_service.create_service(db, service, business_id=business_id)
    result = crud_service.get_service(db, result.id)
    return _service_out(result)
@router.get("/", response_model=PaginatedResponse[ServiceOut])
def list_services(
    specialist_id: Optional[int] = None,
    active_only: bool = False,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    per_page: int = Query(20, ge=1, le=100),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = current_user.business_id if hasattr(current_user, 'business_id') else None
    from app.api.core.permissions import get_filtered_specialist_id, can_manage_services, get_staff_record
    from app.api.core.section_access import staff_allows
    staff = get_staff_record(db, current_user)
    # whoever sees the visits needs the services to book one; changing them is another right
    if not can_manage_services(current_user, db) and not (staff and staff_allows(db, current_user, "visits", "view")):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    employee_specialist_ids = None  
    if current_user.role == "admin":
        if business_id:
            from app.db.models.employee import Employee
            from app.api.core.permissions import get_business_owner_ids_for_filter
            owner_ids = get_business_owner_ids_for_filter(current_user, db)
            if not owner_ids:
                owner_ids = [current_user.id]
            employees = db.query(Employee.employee_user_id).filter(
                Employee.business_owner_id.in_(owner_ids),
                Employee.is_active == True
            ).all()
            employee_specialist_ids = [emp[0] for emp in employees] if employees else []
        if specialist_id:
            pass
        else:
            specialist_id = None
    elif current_user.role == "business_owner":
        from app.db.models.employee import Employee
        employees = db.query(Employee.employee_user_id).filter(
            owner_staff_clause(current_user.id),
            Employee.is_active == True
        ).all()
        employee_specialist_ids = [emp[0] for emp in employees] if employees else []
        specialist_id = None  
    elif staff:
        # the whole salon's list, like the visit form of the owner: a colleague's service can be booked too
        business_id, specialist_id = get_user_business_id(current_user, db) or 0, None
    else:
        # a solo specialist only ever lists their own services, whatever specialist_id says
        specialist_id = get_filtered_specialist_id(current_user)
    pagination = PaginationParams(page=page, per_page=per_page)
    is_active_filter = True if active_only else None
    services, total = crud_service.list_services(
        db, 
        specialist_id=specialist_id, 
        business_id=business_id,  
        employee_specialist_ids=employee_specialist_ids,  
        is_active=is_active_filter,
        pagination=pagination
    )
    localized_items = [_service_out(s) for s in services]
    return PaginatedResponse.create(
        items=localized_items,
        total=total,
        page=page,
        per_page=per_page,
    )
@router.get("/{service_id}", response_model=ServiceOut)
def get_service(
    service_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    service = crud_service.get_service(db, service_id)
    if not service:
        raise HTTPException(status_code=404, detail=_("service_not_found", locale))
    from app.api.core.permissions import check_service_access
    if not check_service_access(db, current_user, service):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    return _service_out(service)
def _service_for_norms(db: Session, current_user: User, service_id: int, locale: str) -> Service:
    service = crud_service.get_service(db, service_id)
    if not service:
        raise HTTPException(status_code=404, detail=_("service_not_found", locale))
    from app.api.core.permissions import check_service_access
    if not check_service_access(db, current_user, service):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if service.business_id is None:
        # norms write off the salon's stock; a service outside a salon has none
        raise HTTPException(status_code=404, detail=_("service_not_found", locale))
    return service


@router.get("/{service_id}/materials", response_model=list[ServiceMaterialOut],
            summary="The products one service uses up (R6)")
def get_service_materials(
    service_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    service = _service_for_norms(db, current_user, service_id, locale)
    from app.api.core import material_norms
    return material_norms.norms_out(db, service)


@router.put("/{service_id}/materials", response_model=list[ServiceMaterialOut],
            summary="Replace the products one service uses up (R6); completing a visit writes them off")
def put_service_materials(
    service_id: int,
    payload: ServiceMaterialsIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    service = _service_for_norms(db, current_user, service_id, locale)
    if not _may_change(db, current_user, service):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    from app.api.core import material_norms
    if not material_norms.products_of(db, service.business_id, [row.product_id for row in payload.materials]):
        raise HTTPException(status_code=404, detail=_("product_not_found", locale))
    material_norms.replace_norms(db, service, payload.materials)
    db.commit()
    return material_norms.norms_out(db, service)


@router.put("/{service_id}", response_model=ServiceOut)
def update_service(
    service_id: int,
    payload: ServiceUpdate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    service = crud_service.get_service(db, service_id)
    if not service:
        raise HTTPException(status_code=404, detail=_("service_not_found", locale))
    if not _may_change(db, current_user, service):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    _check_specialists(db, current_user, [payload.specialist_id] + (payload.specialist_ids or []), locale)
    _check_seats(db, service.business_id, payload.capacity if payload.capacity != service.capacity else None, locale)
    result = crud_service.update_service(db, service, payload)
    result = crud_service.get_service(db, result.id)
    return _service_out(result)
@router.delete("/{service_id}")
def delete_service(
    service_id: int,
    hard_delete_flag: bool = Query(False, description="Permanently delete (admin only)", alias="hard_delete"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    service = crud_service.get_service(db, service_id)
    if not service:
        raise HTTPException(status_code=404, detail=_("service_not_found", locale))
    if not _may_change(db, current_user, service):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if hard_delete_flag and current_user.role == "admin":
        hard_delete(db, service)
        return {"message": "Service permanently deleted"}
    else:
        soft_delete(db, service)
        return {"message": "Service deleted (soft delete)"}
@router.post("/{service_id}/restore")
def restore_service(
    service_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    service = crud_service.get_service(db, service_id, include_deleted=True)
    if not service:
        raise HTTPException(status_code=404, detail=_("service_not_found", locale))
    if not _may_change(db, current_user, service):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    restore_soft_deleted(db, service)
    return {"message": "Service restored successfully"}
@router.get("/export/csv")
@limiter.limit(EXPORT_LIMIT)
def export_services_csv(
    request: Request,
    specialist_id: Optional[int] = None,
    active_only: bool = False,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.export import export_to_csv, prepare_service_export_data
    from app.api.core.permissions import can_manage_services
    # same gate as the service list - the whole catalog with prices is a management view
    if not can_manage_services(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    business_id = current_user.business_id if hasattr(current_user, 'business_id') else None
    if current_user.role == "business_owner" and business_id:
        specialist_id = None  # the whole business
    elif current_user.role != "admin":
        specialist_id = current_user.id
    services, _total = crud_service.list_services(
        db,
        specialist_id=specialist_id,
        business_id=business_id,
        # False means "don't filter", not "inactive only"
        is_active=True if active_only else None,
        include_deleted=False,
        include_archived=False,
    )
    export_data = prepare_service_export_data(services)
    return export_to_csv(export_data, filename="services_export.csv")
@router.get("/export/excel")
@limiter.limit(EXPORT_LIMIT)
def export_services_excel(
    request: Request,
    specialist_id: Optional[int] = None,
    active_only: bool = False,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    from app.api.core.export import export_to_excel, prepare_service_export_data
    from app.api.core.permissions import can_manage_services
    # same gate as the service list - the whole catalog with prices is a management view
    if not can_manage_services(current_user, db):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    business_id = current_user.business_id if hasattr(current_user, 'business_id') else None
    if current_user.role == "business_owner" and business_id:
        specialist_id = None  # the whole business
    elif current_user.role != "admin":
        specialist_id = current_user.id
    services, _total = crud_service.list_services(
        db,
        specialist_id=specialist_id,
        business_id=business_id,
        # False means "don't filter", not "inactive only"
        is_active=True if active_only else None,
        include_deleted=False,
        include_archived=False,
    )
    export_data = prepare_service_export_data(services)
    return export_to_excel(export_data, filename="services_export.xlsx", sheet_name="Services")
