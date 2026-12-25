"""Tasks for the salon's people (R7).

Owners and admins see and manage all of the salon's tasks; staff see the tasks given to them and may give tasks
only to themselves. Everything goes by the salon the user works in now, so salons never see each other's tasks.
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import case, or_
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.pagination import PaginatedResponse
from app.api.core.permissions import (
    get_accessible_client_ids, get_staff_record, require_business_id, salon_staff_clause, super_owner_id,
)
from app.db.models.business_owner import BusinessOwner
from app.db.models.employee import Employee
from app.db.models.staff_task import StaffTask
from app.db.models.user import User
from app.schemas.staff_task import (
    StaffTaskCreate, StaffTaskOut, StaffTasksCreatedOut, StaffTasksForClientsIn, StaffTaskUpdate,
)

router = APIRouter()

STAFF_ROLES = ("admin", "business_owner", "specialist", "employee")


def _manager(db: Session, user: User) -> bool:
    # owners, admins and a solo specialist run the salon; anyone with a staff row works in it
    return get_staff_record(db, user) is None


def _salon_member(db: Session, business_id: int, user_id: int) -> bool:
    if super_owner_id(db, business_id) == user_id:
        return True
    if db.query(BusinessOwner.user_id).filter(BusinessOwner.business_id == business_id,
                                              BusinessOwner.user_id == user_id).first():
        return True
    if db.query(User.id).filter(User.id == user_id, User.business_id == business_id,
                                User.role.in_(("business_owner", "admin", "specialist")),
                                User.employer_id.is_(None), User.deleted_at.is_(None)).first():
        return True
    return db.query(Employee.id).filter(salon_staff_clause(business_id), Employee.employee_user_id == user_id,
                                        Employee.is_active == True).first() is not None  # noqa: E712


def _check_assignee(db: Session, user: User, business_id: int, assignee_id: int, locale: str) -> None:
    if not _manager(db, user) and assignee_id != user.id:
        raise HTTPException(status_code=403, detail=_("task_assign_self_only", locale))
    if not _salon_member(db, business_id, assignee_id):
        raise HTTPException(status_code=422, detail=_("task_assignee_not_in_salon", locale))


def _visible_clients(db: Session, user: User) -> set[int]:
    return get_accessible_client_ids(db, user) or set()


def _check_client(db: Session, user: User, client_id: Optional[int], locale: str) -> None:
    if client_id is not None and client_id not in _visible_clients(db, user):
        raise HTTPException(status_code=404, detail=_("client_not_found", locale))


def _out(task: StaffTask) -> StaffTaskOut:
    out = StaffTaskOut.model_validate(task)
    out.assignee_name = task.assignee.full_name if task.assignee else None
    out.client_name = task.client.full_name if task.client else None
    out.created_by_name = task.created_by.full_name if task.created_by else None
    return out


def _task_or_404(db: Session, user: User, business_id: int, task_id: int, locale: str) -> StaffTask:
    query = db.query(StaffTask).filter(StaffTask.id == task_id, StaffTask.business_id == business_id)
    if not _manager(db, user):
        query = query.filter(StaffTask.assignee_id == user.id)
    task = query.first()
    if task is None:
        raise HTTPException(status_code=404, detail=_("task_not_found", locale))
    return task


@router.get("/", response_model=PaginatedResponse[StaffTaskOut])
def list_tasks(
    scope: Literal["mine", "all"] = Query("mine"),
    status: Optional[Literal["open", "done"]] = Query(None),
    client_id: Optional[int] = Query(None, ge=1),
    page: int = Query(1, ge=1, le=100_000),
    per_page: int = Query(50, ge=1, le=100),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    query = db.query(StaffTask).filter(StaffTask.business_id == business_id)
    if scope == "all":
        if not _manager(db, current_user):
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    else:
        query = query.filter(StaffTask.assignee_id == current_user.id)
    if status:
        query = query.filter(StaffTask.status == status)
    if client_id is not None:
        query = query.filter(StaffTask.client_id == client_id)
    if not _manager(db, current_user):
        # staff see their tasks about clients they may see, and tasks about nobody
        query = query.filter(or_(StaffTask.client_id.is_(None),
                                 StaffTask.client_id.in_(_visible_clients(db, current_user))))
    total = query.count()
    rows = (query.order_by(case((StaffTask.status == "open", 0), else_=1), StaffTask.due_at.asc().nulls_last(),
                           StaffTask.completed_at.desc().nulls_last(), StaffTask.id)
            .offset((page - 1) * per_page).limit(per_page).all())
    return PaginatedResponse[StaffTaskOut].create([_out(task) for task in rows], total, page, per_page)


@router.post("/", response_model=StaffTaskOut, status_code=201)
def create_task(
    payload: StaffTaskCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    _check_assignee(db, current_user, business_id, payload.assignee_id, locale)
    _check_client(db, current_user, payload.client_id, locale)
    task = StaffTask(business_id=business_id, created_by_id=current_user.id, status="open",
                     **payload.model_dump())
    db.add(task)
    db.commit()
    db.refresh(task)
    return _out(task)


@router.post("/for-clients", response_model=StaffTasksCreatedOut)
def create_tasks_for_clients(
    payload: StaffTasksForClientsIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    """The "task" action of a segment (D4): one task per client."""
    business_id = require_business_id(current_user, db, locale)
    _check_assignee(db, current_user, business_id, payload.assignee_id, locale)
    visible = _visible_clients(db, current_user)
    if payload.client_ids is not None:
        wanted = set(payload.client_ids)
        if not wanted <= visible:
            raise HTTPException(status_code=404, detail=_("client_not_found", locale))
    else:
        from app.api.core.client_filters import matching_client_ids
        wanted = matching_client_ids(db, business_id, payload.filters.model_dump(exclude_none=True), within=visible)
    if len(wanted) > 500:
        raise HTTPException(status_code=422, detail=_("task_too_many_clients", locale))
    now = utcnow()
    for client_id in sorted(wanted):
        db.add(StaffTask(business_id=business_id, title=payload.title, description=payload.description,
                         assignee_id=payload.assignee_id, client_id=client_id, due_at=payload.due_at,
                         status="open", created_by_id=current_user.id, created_at=now, updated_at=now))
    db.commit()
    return StaffTasksCreatedOut(created=len(wanted))


@router.patch("/{task_id}", response_model=StaffTaskOut)
def update_task(
    task_id: int,
    payload: StaffTaskUpdate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    task = _task_or_404(db, current_user, business_id, task_id, locale)
    sent = payload.model_fields_set
    if "title" in sent and payload.title is None:
        raise HTTPException(status_code=422, detail=_("task_title_required", locale))
    if "assignee_id" in sent:
        if payload.assignee_id is None:
            raise HTTPException(status_code=422, detail=_("task_assignee_not_in_salon", locale))
        _check_assignee(db, current_user, business_id, payload.assignee_id, locale)
    if "client_id" in sent:
        _check_client(db, current_user, payload.client_id, locale)
    for field in ("title", "description", "assignee_id", "client_id", "due_at"):
        if field in sent:
            setattr(task, field, getattr(payload, field))
    if "status" in sent and payload.status and payload.status != task.status:
        task.status = payload.status
        task.completed_at = utcnow() if payload.status == "done" else None
    db.commit()
    db.refresh(task)
    return _out(task)


@router.delete("/{task_id}", status_code=204)
def delete_task(
    task_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required(*STAFF_ROLES)),
    locale: str = Depends(deps.get_locale),
):
    business_id = require_business_id(current_user, db, locale)
    task = _task_or_404(db, current_user, business_id, task_id, locale)
    db.delete(task)
    db.commit()
    return Response(status_code=204)
