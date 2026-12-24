from typing import Optional, List
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from app.api import deps
from app.schemas.datetimes import UtcDatetime
from app.api.core.i18n import _
from app.api.core.pagination import MAX_PAGE, PaginatedResponse
from app.db.models.user import User
from app.schemas.product import ProductCreate, ProductUpdate, ProductOut, ProductStockOut
from app.schemas.product_usage import ProductUsageCreate, ProductUsageOut
from app.api.crud import crud_product, crud_product_usage
from app.api.core.logger import logger
from app.api.core.permissions import require_business_id
from app.api.core.section_access import section_writer
router = APIRouter()
# the owner, or staff whose role gives "stock" at edit (W52)
stock_writer = section_writer("stock")
@router.post("/", response_model=ProductOut)
def create_product(
    product: ProductCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(stock_writer),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    if product.business_id != business_id:
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    try:
        result = crud_product.create_product(db, product)
        logger.info(f"Created product {result.id} by user {current_user.id}")
        return result
    except crud_product.BarcodeTaken:
        raise HTTPException(status_code=409, detail={
            "code": "product_barcode_taken", "message": _("product_barcode_taken", locale)}) from None
    except ValueError as e:
        logger.error(f"Error creating product: {e}")
        raise HTTPException(status_code=400, detail=str(e))
@router.get("/", response_model=PaginatedResponse[ProductOut])
def list_products(
    category: Optional[str] = Query(None, description="Filter by category"),
    is_active: Optional[bool] = Query(True, description="Filter by active flag"),
    search: Optional[str] = Query(None, description="Search by name, description, barcode"),
    low_stock_only: bool = Query(False, description="Only low-stock products"),
    page: int = Query(1, ge=1, le=MAX_PAGE),
    per_page: int = Query(20, ge=1, le=100),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    skip = (page - 1) * per_page
    query = crud_product.query_products(
        db,
        business_id=business_id,
        category=category,
        is_active=is_active,
        search=search,
        low_stock_only=low_stock_only,
    )
    total = query.order_by(None).count()
    products = query.offset(skip).limit(per_page).all()
    return PaginatedResponse.create(
        items=[p for p in products],
        total=total,
        page=page,
        per_page=per_page,
    )
@router.get("/low-stock", response_model=List[ProductStockOut])
def get_low_stock_products(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    products = crud_product.get_low_stock_products(db, business_id=business_id)
    result = []
    for p in products:
        result.append(ProductStockOut(
            id=p.id,
            name=p.name,
            quantity=p.quantity,
            min_quantity=p.min_quantity,
            unit=p.unit,
            is_low_stock=True,
        ))
    return [r for r in result]
@router.post("/usage", response_model=ProductUsageOut)
def create_product_usage(
    usage: ProductUsageCreate,
    auto_reduce_stock: bool = Query(True, description="Deduct from stock automatically"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    if not usage.used_by_id:
        usage.used_by_id = current_user.id
    # whoever, whomever and on which visit - all of it has to be ours
    from app.api.core.permissions import check_client_access, check_specialist_in_scope, check_visit_access
    if usage.client_id is not None and not check_client_access(db, current_user, usage.client_id):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if not check_specialist_in_scope(db, current_user, usage.used_by_id):
        raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    if usage.visit_id is not None:
        from app.api.crud import crud_visit
        visit = crud_visit.get_visit(db, usage.visit_id)
        if not visit or not check_visit_access(db, current_user, visit):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    try:
        result = crud_product_usage.create_product_usage(db, usage, business_id, auto_reduce_stock=auto_reduce_stock)
        logger.info(f"Created product usage {result.id} by user {current_user.id}")
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
@router.get("/usage", response_model=PaginatedResponse[ProductUsageOut])
def list_product_usages(
    product_id: Optional[int] = Query(None),
    visit_id: Optional[int] = Query(None),
    client_id: Optional[int] = Query(None),
    date_from: Optional[UtcDatetime] = Query(None),
    date_to: Optional[UtcDatetime] = Query(None),
    page: int = Query(1, ge=1, le=MAX_PAGE),
    per_page: int = Query(20, ge=1, le=100),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    skip = (page - 1) * per_page
    usages = crud_product_usage.list_product_usages(
        db,
        business_id=business_id,
        product_id=product_id,
        visit_id=visit_id,
        client_id=client_id,
        date_from=date_from,
        date_to=date_to,
        skip=skip,
        limit=per_page,
    )
    from app.db.models.product_usage import ProductUsage
    total = db.query(ProductUsage).filter(ProductUsage.business_id == business_id).count()
    return PaginatedResponse.create(
        items=[u for u in usages],
        total=total,
        page=page,
        per_page=per_page,
    )

@router.get("/{product_id}", response_model=ProductOut)
def get_product(
    product_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    product = crud_product.get_product(db, product_id, business_id)
    if not product:
        raise HTTPException(status_code=404, detail=_("product_not_found", locale))
    return product
@router.put("/{product_id}", response_model=ProductOut)
def update_product(
    product_id: int,
    product: ProductUpdate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(stock_writer),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    db_product = crud_product.get_product(db, product_id, business_id)
    if not db_product:
        raise HTTPException(status_code=404, detail=_("product_not_found", locale))
    try:
        result = crud_product.update_product(db, db_product, product)
        logger.info(f"Updated product {product_id} by user {current_user.id}")
        return result
    except crud_product.BarcodeTaken:
        raise HTTPException(status_code=409, detail={
            "code": "product_barcode_taken", "message": _("product_barcode_taken", locale)}) from None
    except ValueError as e:
        logger.error(f"Error updating product: {e}")
        raise HTTPException(status_code=400, detail=str(e))
@router.delete("/{product_id}")
def delete_product(
    product_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(stock_writer),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    success = crud_product.delete_product(db, product_id, business_id)
    if not success:
        raise HTTPException(status_code=404, detail=_("product_not_found", locale))
    logger.info(f"Deleted product {product_id} by user {current_user.id}")
    return {"message": _("product_deleted", locale)}
@router.post("/{product_id}/add-quantity")
def add_product_quantity(
    product_id: int,
    quantity: float = Query(..., gt=0, description="Quantity to add"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(stock_writer),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    product = crud_product.add_product_quantity(db, product_id, quantity, business_id)
    if not product:
        raise HTTPException(status_code=404, detail=_("product_not_found", locale))
    logger.info(f"Added {quantity} to product {product_id} by user {current_user.id}")
    return product
@router.post("/{product_id}/reduce-quantity")
def reduce_product_quantity_endpoint(
    product_id: int,
    quantity: float = Query(..., gt=0, description="Quantity to deduct"),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    try:
        product = crud_product.reduce_product_quantity(db, product_id, quantity, business_id)
        if not product:
            raise HTTPException(status_code=404, detail=_("product_not_found", locale))
        logger.info(f"Reduced {quantity} from product {product_id} by user {current_user.id}")
        return product
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))