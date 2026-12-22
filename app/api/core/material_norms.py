"""Material norms per service (R6): which products a service uses up and how much.

Completing a visit writes its services' norms off once - product usages with source "norm", the stock goes down;
taking the visit back from completed deletes them and returns the stock. The write-off happens in the visit's own
transaction, so it never lands twice. A completed visit is never refused for short stock: the count can go below
zero and shows the shortfall. Payroll and the profit report read these usages like any other on the visit.
"""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy.orm import Session

from app.db.models.product import Product
from app.db.models.product_usage import ProductUsage
from app.db.models.service_material import ServiceMaterial

NORM = "norm"


def products_of(db: Session, business_id: int, product_ids: list[int]) -> bool:
    """Every product is the salon's own (none given - nothing to check)."""
    if not product_ids:
        return True
    found = db.query(Product.id).filter(Product.id.in_(product_ids), Product.business_id == business_id).count()
    return found == len(set(product_ids))


def replace_norms(db: Session, service, rows) -> None:
    db.query(ServiceMaterial).filter(ServiceMaterial.service_id == service.id).delete(synchronize_session=False)
    for row in rows:
        db.add(ServiceMaterial(business_id=service.business_id, service_id=service.id, product_id=row.product_id,
                               quantity=row.quantity))
    db.flush()


def norms_out(db: Session, service) -> list[dict]:
    rows = (db.query(ServiceMaterial, Product.name, Product.unit)
            .join(Product, Product.id == ServiceMaterial.product_id)
            .filter(ServiceMaterial.service_id == service.id, Product.business_id == service.business_id)
            .order_by(ServiceMaterial.id).all())
    return [{"product_id": norm.product_id, "product_name": name, "unit": unit, "quantity": norm.quantity}
            for norm, name, unit in rows]


def _service_ids(visit) -> list[int]:
    lines = [item.service_id for item in (getattr(visit, "items", None) or []) if item.service_id]
    if lines:
        return lines
    return [visit.service_id] if visit.service_id else []


def _written_off(db: Session, visit_id: int) -> list[ProductUsage]:
    return db.query(ProductUsage).filter(ProductUsage.visit_id == visit_id, ProductUsage.source == NORM).all()


def write_off(db: Session, visit) -> None:
    """Write the norms of a completed visit off, once. Changes stay in the caller's transaction."""
    if not visit.business_id or visit.status != "completed" or _written_off(db, visit.id):
        return
    needed: dict[int, Decimal] = defaultdict(Decimal)
    for service_id in _service_ids(visit):
        for norm in db.query(ServiceMaterial).filter(ServiceMaterial.service_id == service_id,
                                                      ServiceMaterial.business_id == visit.business_id):
            needed[norm.product_id] += Decimal(norm.quantity)
    for product_id, quantity in needed.items():
        product = db.query(Product).filter(Product.id == product_id, Product.business_id == visit.business_id) \
            .with_for_update().first()
        if product is None:
            continue
        product.quantity = float(Decimal(str(product.quantity or 0)) - quantity)
        db.add(ProductUsage(product_id=product_id, visit_id=visit.id, business_id=visit.business_id,
                            quantity=float(quantity), client_id=visit.client_id, source=NORM,
                            usage_date=visit.date_start, notes="Service norm"))
    db.flush()


def give_back(db: Session, visit) -> None:
    """A visit taken back from completed returns what its norms wrote off."""
    for usage in _written_off(db, visit.id):
        product = db.query(Product).filter(Product.id == usage.product_id).with_for_update().first()
        if product is not None:
            product.quantity = float(Decimal(str(product.quantity or 0)) + Decimal(str(usage.quantity)))
        db.delete(usage)
    db.flush()


def follow_status(db: Session, visit, previous_status) -> None:
    """Call after a visit's status may have changed."""
    if visit.status == "completed" and previous_status != "completed":
        write_off(db, visit)
    elif previous_status == "completed" and visit.status != "completed":
        give_back(db, visit)
