from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from app.api import deps
from app.api.core.i18n import _
from app.api.crud import crud_schedule
from app.db.models.user import User
from app.schemas.work_schedule import (WorkScheduleCopy, WorkScheduleCopyOut, WorkScheduleCreate, WorkScheduleOut,
                                       WorkScheduleUpdate)
from app.schemas.schedule_exception import (
    ScheduleExceptionCreate,
    ScheduleExceptionOut,
    ScheduleExceptionUpdate,
)
from app.schemas.block_slot import BlockSlotCreate, BlockSlotOut, BlockSlotUpdate
from app.schemas.schedule_calendar import SpecialistScheduleOut
from app.api.core.permissions import owner_staff_clause
router = APIRouter()

def _can_manage_schedule(db: Session, user: User, specialist_id: int, level: str = "edit") -> bool:
    return _can_manage_schedules(db, user, {specialist_id}, level)

def _can_manage_schedules(db: Session, user: User, specialist_ids: set[int], level: str = "edit") -> bool:
    """Admin: anyone; a master: themselves; an owner: also their active employees; a staff member whose role gives
    "settings" (W56): the salon's active staff and its owner - "view" reads, "edit" changes. One query for any number."""
    if user.role == "admin":
        return True
    others = specialist_ids - {user.id}
    if not others:
        return True
    owner_id = user.id
    if user.role != "business_owner":
        from app.api.core.section_access import settings_owner_id
        owner_id = settings_owner_id(db, user, level)
        if not owner_id:
            return False
        others = others - {owner_id}
        if not others:
            return True
    from app.db.models.employee import Employee
    allowed = {row[0] for row in db.query(Employee.employee_user_id).join(User, Employee.employee_user_id == User.id).filter(
        owner_staff_clause(owner_id),
        Employee.employee_user_id.in_(others),
        Employee.is_active.is_(True),
        User.deleted_at.is_(None),
    )}
    return others <= allowed

MAX_CALENDAR_SPECIALISTS = 100
MAX_CALENDAR_DAYS = 31

@router.get("/calendar", response_model=list[SpecialistScheduleOut])
def calendar_schedules(
    date_from: date,
    date_to: date,
    specialist_id: list[int] = Query(..., min_length=1, max_length=MAX_CALENDAR_SPECIALISTS),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    """Work hours, blocks and day-offs of several masters for the calendar, in one call.

    The same masters as in /work, /blocks and /exceptions are visible; one that isn't refuses the
    whole call. Blocks and day-offs come only for the asked days (blocks with a day of margin).
    """
    if date_to < date_from:
        raise HTTPException(status_code=422, detail="date_to cannot be earlier than date_from")
    if (date_to - date_from).days >= MAX_CALENDAR_DAYS:
        raise HTTPException(status_code=422, detail=f"At most {MAX_CALENDAR_DAYS} days at once")
    ids = list(dict.fromkeys(specialist_id))
    if not _can_manage_schedules(db, current_user, set(ids), "view"):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    rows = crud_schedule.calendar_schedules(db, ids, date_from, date_to)
    return [rows[sid] for sid in ids]

@router.post("/work", response_model=WorkScheduleOut)
def create_work_schedule(
    payload: WorkScheduleCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    if not _can_manage_schedule(db, current_user, payload.specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    return crud_schedule.create_work_schedule(db, payload)
@router.post("/work/copy", response_model=WorkScheduleCopyOut, summary="Copy a day to other days or the week to other masters")
def copy_work_schedule(
    payload: WorkScheduleCopy,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    # XT-1172: the source is read, every target is written
    targets = set(payload.to_specialist_ids or [payload.from_specialist_id])
    if not _can_manage_schedule(db, current_user, payload.from_specialist_id, "view") \
            or not _can_manage_schedules(db, current_user, targets):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    return WorkScheduleCopyOut(copied=crud_schedule.copy_work_schedules(db, payload))


@router.get("/work", response_model=list[WorkScheduleOut])
def list_work_schedules(
    specialist_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    if not _can_manage_schedule(db, current_user, specialist_id, "view"):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    return crud_schedule.list_work_schedules(db, specialist_id)
@router.put("/work/{ws_id}", response_model=WorkScheduleOut)
def update_work_schedule(
    ws_id: int,
    payload: WorkScheduleUpdate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    ws = crud_schedule.get_work_schedule(db, ws_id)
    if not ws:
        raise HTTPException(status_code=404, detail="Not found")
    if not _can_manage_schedule(db, current_user, ws.specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    return crud_schedule.update_work_schedule(db, ws, payload)


@router.delete("/work/{ws_id}")
def delete_work_schedule(
    ws_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    ws = crud_schedule.get_work_schedule(db, ws_id)
    if not ws:
        raise HTTPException(status_code=404, detail="Not found")
    if not _can_manage_schedule(db, current_user, ws.specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    crud_schedule.delete_work_schedule(db, ws)
    return {"ok": True}
@router.post("/blocks", response_model=BlockSlotOut)
def create_block(
    payload: BlockSlotCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    if not _can_manage_schedule(db, current_user, payload.specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    return crud_schedule.create_block_slot(db, payload)
@router.get("/blocks", response_model=list[BlockSlotOut])
def list_blocks(
    specialist_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    if not _can_manage_schedule(db, current_user, specialist_id, "view"):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    return crud_schedule.list_block_slots(db, specialist_id)
@router.put("/blocks/{block_id}", response_model=BlockSlotOut)
def update_block(
    block_id: int,
    payload: BlockSlotUpdate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    blk = crud_schedule.get_block_slot(db, block_id)
    if not blk:
        raise HTTPException(status_code=404, detail="Not found")
    if not _can_manage_schedule(db, current_user, blk.specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    return crud_schedule.update_block_slot(db, blk, payload)


@router.delete("/blocks/{block_id}")
def delete_block(
    block_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    blk = crud_schedule.get_block_slot(db, block_id)
    if not blk:
        raise HTTPException(status_code=404, detail="Not found")
    if not _can_manage_schedule(db, current_user, blk.specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    crud_schedule.delete_block_slot(db, blk)
    return {"ok": True}


@router.post("/exceptions", response_model=ScheduleExceptionOut)
def create_schedule_exception(
    payload: ScheduleExceptionCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    if not _can_manage_schedule(db, current_user, payload.specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    return crud_schedule.create_schedule_exception(db, payload)


@router.get("/exceptions", response_model=list[ScheduleExceptionOut])
def list_schedule_exceptions(
    specialist_id: int,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    if not _can_manage_schedule(db, current_user, specialist_id, "view"):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    if date_from is not None and date_to is not None and date_to < date_from:
        raise HTTPException(status_code=422, detail="date_to cannot be earlier than date_from")
    return crud_schedule.list_schedule_exceptions(db, specialist_id, date_from, date_to)


@router.put("/exceptions/{exception_id}", response_model=ScheduleExceptionOut)
def update_schedule_exception(
    exception_id: int,
    payload: ScheduleExceptionUpdate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    obj = crud_schedule.get_schedule_exception(db, exception_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Not found")
    if not _can_manage_schedule(db, current_user, obj.specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    return crud_schedule.update_schedule_exception(db, obj, payload)


@router.delete("/exceptions/{exception_id}")
def delete_schedule_exception(
    exception_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.role_required("admin", "business_owner", "specialist", "employee")),
):
    obj = crud_schedule.get_schedule_exception(db, exception_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Not found")
    if not _can_manage_schedule(db, current_user, obj.specialist_id):
        raise HTTPException(status_code=403, detail=_("not_allowed"))
    crud_schedule.delete_schedule_exception(db, obj)
    return {"ok": True}
