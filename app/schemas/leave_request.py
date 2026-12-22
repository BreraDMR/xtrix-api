from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.base import InputModel
from app.schemas.datetimes import UtcDatetime

LeaveKind = Literal["vacation", "sick", "day_off"]
LeaveStatus = Literal["pending", "approved", "rejected", "cancelled"]


class LeaveRequestCreate(InputModel):
    kind: LeaveKind
    date_from: date
    date_to: date
    note: Optional[str] = Field(None, max_length=1000)


class LeaveApproveIn(InputModel):
    # the manager has seen the visits on those days; without it approval stops at them
    acknowledge_visits: bool = False


class LeaveRejectIn(InputModel):
    note: Optional[str] = Field(None, max_length=1000)


class LeaveRequestOut(BaseModel):
    id: int
    specialist_id: int
    specialist_name: Optional[str] = None
    kind: LeaveKind
    date_from: date
    date_to: date
    note: Optional[str] = None
    status: LeaveStatus
    decided_by_name: Optional[str] = None
    decided_at: Optional[UtcDatetime] = None
    decision_note: Optional[str] = None
    created_at: UtcDatetime
    # visits of the master on those days that still stand (not cancelled, not no-shows)
    visits_in_period: int = 0
    model_config = ConfigDict(from_attributes=True)


class LeaveVisitOut(BaseModel):
    id: int
    date_start: UtcDatetime
    client_name: Optional[str] = None
    status: Optional[str] = None

