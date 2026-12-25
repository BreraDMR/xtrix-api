"""Stock locations, receipts, transfers, counts, the stock journal (I4a) and product sales (I4b).

`products.quantity` stays the salon's total, so the old ways of adding and writing off stock keep working
(they take from the main location). The main location is implicit: total minus the extra locations.
"""
from decimal import Decimal
from typing import List, Optional

from datetime import date, datetime, time

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.permissions import check_specialist_in_scope, require_business_id
from app.api.core.section_access import section_writer
from app.db.models.business import Business
from app.db.models.product import Product
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.stock import ProductSale, StockLevel, StockLocation, StockMovement
from app.db.models.visit import Visit
from app.db.models.user import User
from app.schemas.stock import (ProductSaleIn, ProductSaleOut, ProductSaleVoidIn, ProductStockLevelsOut, StockCountIn, StockCountResult, StockLevelOut, StockLocationIn,
                               StockLocationOut, StockMovementOut, StockReceiptIn, StockTransferIn)

router = APIRouter()
# the owner, or staff whose role gives "stock" at edit (W52)
writer = section_writer("stock")
# selling happens at the reception: staff too, as writing a product off today
seller = deps.role_required("admin", "business_owner", "specialist", "employee")


def _qty(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.001"))


def _product(db: Session, business_id: int, product_id: int, locale: str) -> Product:
    # the row lock keeps the total and the levels in step under parallel requests
    product = (db.query(Product).filter(Product.id == product_id, Product.business_id == business_id)
               .with_for_update().first())
    if product is None:
        raise HTTPException(status_code=404, detail=_("product_not_found", locale))
    return product


def _location(db: Session, business_id: int, location_id: Optional[int], locale: str) -> Optional[StockLocation]:
    if location_id is None:
        return None
    location = db.query(StockLocation).filter(StockLocation.id == location_id, StockLocation.business_id == business_id,
                                              StockLocation.archived_at.is_(None)).first()
    if location is None:
        raise HTTPException(status_code=404, detail=_("stock_location_not_found", locale))
    return location


def _level(db: Session, business_id: int, location: StockLocation, product: Product) -> StockLevel:
    level = db.query(StockLevel).filter(StockLevel.location_id == location.id,
                                        StockLevel.product_id == product.id).first()
    if level is None:
        level = StockLevel(business_id=business_id, location_id=location.id, product_id=product.id, quantity=0)
        db.add(level)
        db.flush()
    return level


def _main(db: Session, product: Product) -> Decimal:
    extra = db.query(func.coalesce(func.sum(StockLevel.quantity), 0)).filter(StockLevel.product_id == product.id).scalar()
    return _qty(product.quantity) - _qty(extra)


def _held(db: Session, business_id: int, location: Optional[StockLocation], product: Product) -> Decimal:
    return _main(db, product) if location is None else _qty(_level(db, business_id, location, product).quantity)


def _change(db: Session, business_id: int, location: Optional[StockLocation], product: Product, delta: Decimal):
    """Add `delta` to one location; the main location is what the total leaves over."""
    if location is not None:
        level = _level(db, business_id, location, product)
        level.quantity = _qty(level.quantity) + delta


def _set_total(product: Product, delta: Decimal):
    product.quantity = float(_qty(product.quantity) + delta)


@router.get("/locations", response_model=List[StockLocationOut], summary="The salon's extra stock locations")
def list_locations(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                   locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    return (db.query(StockLocation).filter(StockLocation.business_id == business_id, StockLocation.archived_at.is_(None))
            .order_by(StockLocation.id).all())


@router.post("/locations", response_model=StockLocationOut, status_code=201, summary="Add a stock location")
def create_location(body: StockLocationIn, db: Session = Depends(deps.get_db), current_user: User = Depends(writer),
                    locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    db.query(Business).filter(Business.id == business_id).with_for_update().first()
    name = body.name.strip()
    taken = db.query(StockLocation).filter(StockLocation.business_id == business_id,
                                           StockLocation.archived_at.is_(None),
                                           func.lower(StockLocation.name) == name.lower()).first()
    if taken is not None:
        raise HTTPException(status_code=409, detail=_("stock_location_name_taken", locale))
    location = StockLocation(business_id=business_id, name=name)
    db.add(location)
    db.commit()
    db.refresh(location)
    return location


@router.delete("/locations/{location_id}", status_code=204, summary="Archive an empty stock location")
def archive_location(location_id: int, db: Session = Depends(deps.get_db), current_user: User = Depends(writer),
                     locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    location = _location(db, business_id, location_id, locale)
    held = db.query(StockLevel).filter(StockLevel.location_id == location.id, StockLevel.quantity != 0).first()
    if held is not None:
        raise HTTPException(status_code=409, detail=_("stock_location_not_empty", locale))
    location.archived_at = utcnow()
    db.commit()
    return Response(status_code=204)


@router.get("/products/{product_id}", response_model=ProductStockLevelsOut, summary="A product's stock by location")
def product_levels(product_id: int, db: Session = Depends(deps.get_db),
                   current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    product = db.query(Product).filter(Product.id == product_id, Product.business_id == business_id).first()
    if product is None:
        raise HTTPException(status_code=404, detail=_("product_not_found", locale))
    rows = (db.query(StockLevel, StockLocation).join(StockLocation, StockLocation.id == StockLevel.location_id)
            .filter(StockLevel.product_id == product.id, StockLocation.archived_at.is_(None))
            .order_by(StockLocation.id).all())
    levels = [StockLevelOut(location_id=None, name=None, quantity=_main(db, product))]
    levels += [StockLevelOut(location_id=location.id, name=location.name, quantity=_qty(level.quantity))
               for level, location in rows]
    return ProductStockLevelsOut(product_id=product.id, total=_qty(product.quantity), levels=levels)


@router.post("/receipts", response_model=StockMovementOut, status_code=201, summary="Receive stock (a purchase)")
def receive(body: StockReceiptIn, db: Session = Depends(deps.get_db), current_user: User = Depends(writer),
            locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    product = _product(db, business_id, body.product_id, locale)
    location = _location(db, business_id, body.location_id, locale)
    currency = None
    if body.unit_cost is not None:
        currency = db.query(Business.currency).filter(Business.id == business_id).scalar() or "EUR"
    _change(db, business_id, location, product, body.quantity)
    _set_total(product, body.quantity)
    if body.unit_cost is not None and currency == product.currency:
        # XT-1200: the last purchase is what a unit costs now
        product.purchase_price = body.unit_cost
    movement = StockMovement(business_id=business_id, product_id=product.id, kind="receipt",
                             to_location_id=location.id if location else None, quantity=body.quantity,
                             unit_cost=body.unit_cost, currency=currency,
                             supplier=body.supplier.strip() if body.supplier else None,
                             note=body.note.strip() if body.note else None, created_by_id=current_user.id,
                             occurred_at=utcnow())
    db.add(movement)
    db.commit()
    db.refresh(movement)
    return movement


@router.post("/transfers", response_model=StockMovementOut, status_code=201, summary="Move stock between locations")
def transfer(body: StockTransferIn, db: Session = Depends(deps.get_db), current_user: User = Depends(writer),
             locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    product = _product(db, business_id, body.product_id, locale)
    source = _location(db, business_id, body.from_location_id, locale)
    target = _location(db, business_id, body.to_location_id, locale)
    if body.from_location_id == body.to_location_id:
        raise HTTPException(status_code=422, detail=_("stock_transfer_invalid", locale))
    if _held(db, business_id, source, product) < body.quantity:
        raise HTTPException(status_code=409, detail=_("stock_not_enough", locale))
    _change(db, business_id, source, product, -body.quantity)
    _change(db, business_id, target, product, body.quantity)
    movement = StockMovement(business_id=business_id, product_id=product.id, kind="transfer",
                             from_location_id=body.from_location_id, to_location_id=body.to_location_id,
                             quantity=body.quantity, note=body.note.strip() if body.note else None,
                             created_by_id=current_user.id, occurred_at=utcnow())
    db.add(movement)
    db.commit()
    db.refresh(movement)
    return movement


@router.post("/counts", response_model=List[StockCountResult], status_code=201,
             summary="A stock count at one location: the differences go to the journal")
def count(body: StockCountIn, db: Session = Depends(deps.get_db), current_user: User = Depends(writer),
          locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    location = _location(db, business_id, body.location_id, locale)
    if len({line.product_id for line in body.lines}) != len(body.lines):
        raise HTTPException(status_code=422, detail=_("stock_count_repeated", locale))
    results = []
    now = utcnow()
    for line in sorted(body.lines, key=lambda line: line.product_id):
        product = _product(db, business_id, line.product_id, locale)
        before = _held(db, business_id, location, product)
        difference = _qty(line.counted) - before
        if difference:
            _change(db, business_id, location, product, difference)
            _set_total(product, difference)
            db.add(StockMovement(business_id=business_id, product_id=product.id, kind="count",
                                 to_location_id=location.id if location else None, quantity=difference,
                                 note=body.note.strip() if body.note else None, created_by_id=current_user.id,
                                 occurred_at=now))
        results.append(StockCountResult(product_id=product.id, before=before, counted=_qty(line.counted),
                                        difference=difference))
    db.commit()
    return results


@router.get("/movements", response_model=List[StockMovementOut], summary="The stock journal, newest first")
def movements(product_id: Optional[int] = Query(None), limit: int = Query(100, ge=1, le=500),
              db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
              locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    query = db.query(StockMovement).filter(StockMovement.business_id == business_id)
    if product_id is not None:
        query = query.filter(StockMovement.product_id == product_id)
    return query.order_by(StockMovement.id.desc()).limit(limit).all()


def _sale_out(sale: ProductSale) -> ProductSaleOut:
    return ProductSaleOut(id=sale.id, product_id=sale.product_id, location_id=sale.location_id, client_id=sale.client_id,
                          visit_id=sale.visit_id, specialist_id=sale.specialist_id, quantity=_qty(sale.quantity), unit_price=sale.unit_price,
                          total=sale.total, currency=sale.currency, payment_method=sale.payment_method, note=sale.note,
                          sold_at=sale.sold_at, voided=sale.voided_at is not None, void_reason=sale.void_reason)


def _same_sale(sale: ProductSale, body: ProductSaleIn) -> bool:
    return (sale.product_id == body.product_id and sale.location_id == body.location_id
            and _qty(sale.quantity) == _qty(body.quantity) and sale.payment_method == body.payment_method
            and (body.unit_price is None or Decimal(sale.unit_price) == body.unit_price)
            and sale.client_id == body.client_id and sale.visit_id == body.visit_id
            and (body.specialist_id is None or sale.specialist_id == body.specialist_id))


def _sale_specialist(db: Session, current_user: User, body: ProductSaleIn, visit, locale: str):
    """The master the sale counts for in payroll (R1): the one given, else the visit's master, else the staff
    member selling. An owner or admin selling over the counter credits nobody."""
    if body.specialist_id is not None:
        if not check_specialist_in_scope(db, current_user, body.specialist_id):
            raise HTTPException(status_code=404, detail=_("employee_not_found", locale))
        return body.specialist_id
    if visit is not None:
        return visit.specialist_id
    if current_user.role in ("specialist", "employee"):
        return current_user.id
    return None


@router.post("/sales", response_model=ProductSaleOut, status_code=201,
             responses={200: {"description": "The same client_request_id again: the sale made before"}},
             summary="Sell a product: stock off a location, money onto the account of the payment method")
def sell(body: ProductSaleIn, response: Response, db: Session = Depends(deps.get_db),
         current_user: User = Depends(seller), locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    salon = db.query(Business).filter(Business.id == business_id).with_for_update().first()
    if body.client_request_id:
        before = db.query(ProductSale).filter(ProductSale.business_id == business_id,
                                              ProductSale.client_request_id == body.client_request_id).first()
        if before is not None:
            if not _same_sale(before, body):
                raise HTTPException(status_code=409, detail=_("request_conflict", locale))
            response.status_code = 200
            return _sale_out(before)
    product = _product(db, business_id, body.product_id, locale)
    location = _location(db, business_id, body.location_id, locale)
    if body.client_id is not None and db.query(ClientBusinessRelation).filter(
            ClientBusinessRelation.client_id == body.client_id,
            ClientBusinessRelation.business_id == business_id).first() is None:
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    visit = None
    if body.visit_id is not None:
        visit = db.query(Visit).filter(Visit.id == body.visit_id, Visit.business_id == business_id).first()
        if visit is None:
            raise HTTPException(status_code=404, detail=_("visit_not_found", locale))
    specialist_id = _sale_specialist(db, current_user, body, visit, locale)
    price = body.unit_price
    if price is None:
        if product.price_per_unit is None:
            raise HTTPException(status_code=422, detail=_("sale_price_required", locale))
        price = Decimal(str(product.price_per_unit)).quantize(Decimal("0.01"))
    if _held(db, business_id, location, product) < body.quantity:
        raise HTTPException(status_code=409, detail=_("stock_not_enough", locale))
    _change(db, business_id, location, product, -body.quantity)
    _set_total(product, -body.quantity)
    now = utcnow()
    sale = ProductSale(business_id=business_id, product_id=product.id, location_id=body.location_id,
                       client_id=body.client_id, visit_id=body.visit_id, quantity=body.quantity, unit_price=price,
                       total=(price * body.quantity).quantize(Decimal("0.01")), currency=salon.currency or "EUR",
                       payment_method=body.payment_method, note=body.note.strip() if body.note else None,
                       client_request_id=body.client_request_id, sold_by_id=current_user.id,
                       specialist_id=specialist_id, sold_at=now)
    db.add(sale)
    db.add(StockMovement(business_id=business_id, product_id=product.id, kind="sale",
                         from_location_id=body.location_id, quantity=body.quantity, unit_cost=price,
                         currency=sale.currency, created_by_id=current_user.id, occurred_at=now))
    db.commit()
    db.refresh(sale)
    return _sale_out(sale)


@router.post("/sales/{sale_id}/void", response_model=ProductSaleOut, summary="Void a sale: stock back, money off")
def void_sale(sale_id: int, body: ProductSaleVoidIn, db: Session = Depends(deps.get_db),
              current_user: User = Depends(writer), locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    sale = (db.query(ProductSale).filter(ProductSale.id == sale_id, ProductSale.business_id == business_id)
            .with_for_update().first())
    if sale is None:
        raise HTTPException(status_code=404, detail=_("sale_not_found", locale))
    if sale.voided_at is not None:
        raise HTTPException(status_code=409, detail=_("sale_already_voided", locale))
    product = _product(db, business_id, sale.product_id, locale)
    # an archived location gives the stock back to the main one
    location = db.query(StockLocation).filter(StockLocation.id == sale.location_id,
                                              StockLocation.archived_at.is_(None)).first() if sale.location_id else None
    quantity = _qty(sale.quantity)
    _change(db, business_id, location, product, quantity)
    _set_total(product, quantity)
    now = utcnow()
    sale.voided_at = now
    sale.void_reason = body.reason.strip()
    db.add(StockMovement(business_id=business_id, product_id=product.id, kind="return",
                         to_location_id=location.id if location else None, quantity=quantity,
                         note=sale.void_reason, created_by_id=current_user.id, occurred_at=now))
    db.commit()
    db.refresh(sale)
    return _sale_out(sale)


@router.get("/sales", response_model=List[ProductSaleOut], summary="Product sales, newest first")
def list_sales(date_from: Optional[date] = Query(None), date_to: Optional[date] = Query(None),
               limit: int = Query(100, ge=1, le=500), db: Session = Depends(deps.get_db),
               current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = require_business_id(current_user, db, locale)
    query = db.query(ProductSale).filter(ProductSale.business_id == business_id)
    if date_from:
        query = query.filter(ProductSale.sold_at >= datetime.combine(date_from, time.min))
    if date_to:
        query = query.filter(ProductSale.sold_at <= datetime.combine(date_to, time.max))
    return [_sale_out(sale) for sale in query.order_by(ProductSale.id.desc()).limit(limit)]
