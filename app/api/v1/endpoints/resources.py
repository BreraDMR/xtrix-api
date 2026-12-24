"""The salon's resources (H5): rooms and equipment with a quantity, and the services that use them.

The owner keeps the list (owner-level, like client fields) - or a staff role with "settings: edit" (W65);
everyone in the salon reads it.
Removing a resource archives it: it stops limiting visits, the visits stay as they are.
"""
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.permissions import require_business_id
from app.api.core.role_section import role_section_business_id
from app.db.models.resource import Resource, ServiceResource
from app.db.models.service import Service
from app.db.models.user import User
from app.schemas.resource import ResourceIn, ResourceOut

router = APIRouter()

MAX_RESOURCES = 200


def _active(db: Session, business_id: int):
    return db.query(Resource).filter(Resource.business_id == business_id, Resource.archived_at.is_(None))


def _own(db: Session, business_id: int, resource_id: int, locale: str) -> Resource:
    resource = _active(db, business_id).filter(Resource.id == resource_id).first()
    if resource is None:
        raise HTTPException(status_code=404, detail=_("resource_not_found", locale))
    return resource


def _out(db: Session, resources: list[Resource]) -> list[ResourceOut]:
    links: dict[int, list[int]] = {}
    if resources:
        for resource_id, service_id in (
            db.query(ServiceResource.resource_id, ServiceResource.service_id)
            .filter(ServiceResource.resource_id.in_([resource.id for resource in resources]))
            .order_by(ServiceResource.service_id)
            .all()
        ):
            links.setdefault(resource_id, []).append(service_id)
    return [
        ResourceOut(id=resource.id, name=resource.name, quantity=resource.quantity,
                    service_ids=links.get(resource.id, []))
        for resource in resources
    ]


def _checked_services(db: Session, business_id: int, service_ids: list[int], locale: str) -> list[int]:
    wanted = sorted(set(service_ids))
    if not wanted:
        return []
    found = {
        row.id for row in db.query(Service.id).filter(
            Service.id.in_(wanted), Service.business_id == business_id, Service.deleted_at.is_(None),
        )
    }
    if found != set(wanted):
        # another salon's service looks the same as a missing one
        raise HTTPException(status_code=404, detail=_("service_not_found", locale))
    return wanted


def _name_free(db: Session, business_id: int, name: str, locale: str, resource_id: int | None = None) -> None:
    query = _active(db, business_id).filter(func.lower(Resource.name) == name.casefold())
    if resource_id is not None:
        query = query.filter(Resource.id != resource_id)
    if query.first() is not None:
        raise HTTPException(status_code=409, detail=_("resource_name_taken", locale))


def _link(db: Session, resource: Resource, service_ids: list[int]) -> None:
    db.query(ServiceResource).filter(ServiceResource.resource_id == resource.id).delete(synchronize_session=False)
    for service_id in service_ids:
        db.add(ServiceResource(resource_id=resource.id, service_id=service_id))


@router.get("", response_model=list[ResourceOut], summary="The salon's resources")
def list_resources(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    return _out(db, _active(db, business_id).order_by(func.lower(Resource.name), Resource.id).all())


@router.post("", response_model=ResourceOut, status_code=201, summary="Add a resource")
def create_resource(
    payload: ResourceIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = role_section_business_id(db, current_user, locale, "settings")
    services = _checked_services(db, business_id, payload.service_ids, locale)
    _name_free(db, business_id, payload.name, locale)
    if _active(db, business_id).count() >= MAX_RESOURCES:
        raise HTTPException(status_code=422, detail=_("resource_limit", locale))
    resource = Resource(business_id=business_id, name=payload.name, quantity=payload.quantity)
    db.add(resource)
    db.flush()
    _link(db, resource, services)
    db.commit()
    return _out(db, [resource])[0]


@router.put("/{resource_id}", response_model=ResourceOut, summary="Change a resource")
def update_resource(
    resource_id: int,
    payload: ResourceIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = role_section_business_id(db, current_user, locale, "settings")
    resource = _own(db, business_id, resource_id, locale)
    services = _checked_services(db, business_id, payload.service_ids, locale)
    _name_free(db, business_id, payload.name, locale, resource.id)
    # a lower quantity limits new visits only; the ones already booked stay
    resource.name = payload.name
    resource.quantity = payload.quantity
    _link(db, resource, services)
    db.commit()
    return _out(db, [resource])[0]


@router.delete("/{resource_id}", status_code=204, summary="Remove a resource (it stops limiting visits)")
def delete_resource(
    resource_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = role_section_business_id(db, current_user, locale, "settings")
    resource = _own(db, business_id, resource_id, locale)
    resource.archived_at = utcnow()
    db.commit()
    return Response(status_code=204)
