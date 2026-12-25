from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.base import InputModel
from app.schemas.client_segment import ClientSegmentFilters
from app.schemas.errors import invalid

TaskStatus = Literal["open", "done"]


class _Titled(InputModel):
    @field_validator("title", check_fields=False)
    @classmethod
    def _title(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise invalid("task_title_required", "Give the task a title")
        return value


class StaffTaskCreate(_Titled):
    title: str = Field(..., max_length=200)
    description: Optional[str] = Field(None, max_length=4000)
    assignee_id: int = Field(..., ge=1)
    client_id: Optional[int] = Field(None, ge=1)
    due_at: Optional[datetime] = None


class StaffTaskUpdate(_Titled):
    """Only the fields sent change; due_at and client_id may be cleared with null."""
    title: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = Field(None, max_length=4000)
    assignee_id: Optional[int] = Field(None, ge=1)
    client_id: Optional[int] = Field(None, ge=1)
    due_at: Optional[datetime] = None
    status: Optional[TaskStatus] = None


class StaffTasksForClientsIn(_Titled):
    """One task per client: the ticked ones or everyone the list's filters match (a segment, D4) - never both."""
    title: str = Field(..., max_length=200)
    description: Optional[str] = Field(None, max_length=4000)
    assignee_id: int = Field(..., ge=1)
    due_at: Optional[datetime] = None
    client_ids: Optional[list[int]] = Field(None, min_length=1, max_length=500)
    filters: Optional[ClientSegmentFilters] = None

    @model_validator(mode="after")
    def _one_target(self):
        if (self.client_ids is None) == (self.filters is None):
            raise invalid("task_clients_target", "Send either client_ids or filters")
        return self


class StaffTasksCreatedOut(BaseModel):
    created: int


class StaffTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: Optional[str] = None
    status: TaskStatus
    assignee_id: Optional[int] = None
    assignee_name: Optional[str] = None
    client_id: Optional[int] = None
    client_name: Optional[str] = None
    due_at: Optional[datetime] = None
    created_by_id: Optional[int] = None
    created_by_name: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None
