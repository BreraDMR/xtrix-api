from datetime import time
from pydantic import ConfigDict, BaseModel, Field, field_validator, model_validator
from app.schemas.errors import invalid
from app.schemas.base import InputModel
class WorkScheduleBase(BaseModel):
    weekday: int = Field(..., ge=0, le=6, description="0=Monday, 6=Sunday")
    start_time: time
    end_time: time
    @field_validator('end_time')
    @classmethod
    def validate_time_range(cls, v, info):
        if 'start_time' in info.data:
            from app.api.core.date_validation import validate_time_range
            is_valid, error_msg = validate_time_range(
                info.data['start_time'],
                v
            )
            if not is_valid:
                raise invalid("invalid_time_range", error_msg)
        return v
class WorkScheduleCreate(InputModel, WorkScheduleBase):
    specialist_id: int = Field(..., gt=0)
class WorkScheduleUpdate(InputModel):
    start_time: time | None = None
    end_time: time | None = None

    @model_validator(mode="after")
    def validate_supplied_range(self):
        # a partial update is checked against the stored other end in crud_schedule
        if self.start_time is not None and self.end_time is not None:
            from app.api.core.date_validation import validate_time_range
            is_valid, error_msg = validate_time_range(self.start_time, self.end_time)
            if not is_valid:
                raise invalid("invalid_time_range", error_msg)
        return self
class WorkScheduleOut(WorkScheduleBase):
    id: int
    specialist_id: int
    model_config = ConfigDict(from_attributes=True)



class WorkScheduleCopy(InputModel):
    """XT-1172: one day to other days of the same master, or the whole week to other masters.
    The target days are replaced: their windows become the source's, a source day off empties them."""
    from_specialist_id: int = Field(..., gt=0)
    from_weekday: int | None = Field(None, ge=0, le=6, description="The day to copy; the whole week when left out")
    to_weekdays: list[int] = Field(default_factory=list, max_length=7, description="With from_weekday: the days to fill")
    to_specialist_ids: list[int] = Field(default_factory=list, max_length=100,
                                         description="The masters to fill; the same master when left out")

    @model_validator(mode="after")
    def validate_targets(self):
        if any(day < 0 or day > 6 for day in self.to_weekdays):
            raise invalid("invalid_weekday", "Weekdays are 0 (Monday) to 6 (Sunday)")
        if self.from_weekday is not None and not self.to_weekdays:
            raise invalid("copy_days_required", "Choose the days to copy the day to")
        if self.from_weekday is None and (self.to_weekdays or not self.to_specialist_ids):
            raise invalid("copy_masters_required", "Choose the masters to copy the week to")
        self.to_weekdays = sorted(set(self.to_weekdays))
        self.to_specialist_ids = list(dict.fromkeys(self.to_specialist_ids))
        return self


class WorkScheduleCopyOut(BaseModel):
    copied: int = Field(..., description="Windows written to the targets")
