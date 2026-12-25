"""XT-1209: the employee limit of a «Business: up to N employees» plan.

The N comes from the plan code (admin_up_to_N_employees); a trial or a plan without a number has no limit. A full
salon can't add or bring back an employee, and a plan change can't go below the active staff. Nobody is fired for
being over the limit. All of it waits behind PLAN_EMPLOYEE_LIMITS_ENABLED (off by default) until it is switched on.
"""
import re
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.api.core.config import settings
from app.db.models.employee import Employee
from app.db.models.subscription_plan import SubscriptionPlan

_UP_TO = re.compile(r"_up_to_(\d+)_employees$")


def employee_limit_of(plan: Optional[SubscriptionPlan]) -> Optional[int]:
    if plan is None or plan.is_trial:
        return None
    found = _UP_TO.search(plan.code or "")
    return int(found.group(1)) if found else None


def active_employees(db: Session, owner_id: int) -> int:
    return db.query(Employee).filter(Employee.business_owner_id == owner_id, Employee.is_active.is_(True)).count()


def ensure_room_for_employee(db: Session, owner_id: Optional[int]) -> None:
    """Before hiring or bringing back one more employee of this owner."""
    if not settings.plan_employee_limits_enabled or not owner_id:
        return
    from app.api.crud import crud_subscription
    sub = crud_subscription.get_active_subscription(db, owner_id)
    limit = employee_limit_of(sub.plan if sub else None)
    if limit is None:
        return
    active = active_employees(db, owner_id)
    if active >= limit:
        raise HTTPException(409, detail={"code": "employee_limit_reached", "limit": limit, "active": active,
                                         "message": "The plan's employee limit is reached"})


def ensure_plan_fits_staff(db: Session, owner_id: int, plan: SubscriptionPlan) -> None:
    """Before moving the owner's subscription to `plan`."""
    if not settings.plan_employee_limits_enabled:
        return
    limit = employee_limit_of(plan)
    if limit is None:
        return
    active = active_employees(db, owner_id)
    if active > limit:
        raise HTTPException(400, detail={"code": "plan_too_small_for_staff", "limit": limit, "active": active,
                                         "message": "The salon has more active employees than this plan allows"})
