from typing import Literal, Optional, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.base import InputModel
from app.schemas.datetimes import UtcDatetime

from app.api.core.client_segments import SEGMENTS

ClientSegmentKey = Literal["new", "returning", "lost", "sleeping", "no_next_visit", "birthday_week", "vip", "no_show",
                           "debtors"]
assert get_args(ClientSegmentKey) == SEGMENTS


class ClientSegmentCountOut(BaseModel):
    key: ClientSegmentKey
    clients: int = Field(..., description="Clients in the segment among those the user can see")


ClientAttendanceFilter = Literal["no_show", "late_cancel", "online_booking_blocked"]


class ClientSegmentFilters(InputModel):
    """The client list's own filters (GET /clients/), saved under a name."""
    q: Optional[str] = Field(None, max_length=200)
    gender: Optional[Literal["male", "female", "other"]] = None
    attendance: Optional[ClientAttendanceFilter] = None
    field_id: Optional[int] = Field(None, ge=1)
    field_value: Optional[str] = Field(None, max_length=200)
    tag: Optional[str] = Field(None, max_length=40)
    segment: Optional[ClientSegmentKey] = None
    model_config = ConfigDict(extra="forbid")


class ClientSegmentIn(InputModel):
    name: str = Field(..., min_length=1, max_length=80)
    filters: ClientSegmentFilters = Field(default_factory=ClientSegmentFilters)
    model_config = ConfigDict(extra="forbid")

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("name is empty")
        return cleaned


class ClientSegmentOut(BaseModel):
    id: int
    name: str
    filters: dict
    clients: int = Field(..., description="Clients matching now, among those the user can see")
    created_at: UtcDatetime
    updated_at: UtcDatetime
