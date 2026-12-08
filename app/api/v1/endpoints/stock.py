"""Stock locations, receipts, transfers, counts and the stock journal (I4a).

`products.quantity` stays the salon's total, so the old ways of adding and writing off stock keep working
(they take from the main location). The main location is implicit: total minus the extra locations.
"""
from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.permissions import require_business_id
from app.db.models.business import Business
from app.db.models.product import Product
from app.db.models.stock import StockLevel, StockLocation, StockMovement
from app.db.models.user import User
from app.schemas.stock import (ProductStockLevelsOut, StockCountIn, StockCountResult, StockLevelOut, StockLocationIn,
                               StockLocationOut, StockMovementOut, StockReceiptIn, StockTransferIn)

router = APIRouter()
writer = deps.role_required("admin", "business_owner")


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
