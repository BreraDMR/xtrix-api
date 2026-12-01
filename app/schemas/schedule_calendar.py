from pydantic import BaseModel

from app.schemas.block_slot import BlockSlotOut
from app.schemas.schedule_exception import ScheduleExceptionOut
from app.schemas.work_schedule import WorkScheduleOut


class SpecialistScheduleOut(BaseModel):
    """Everything the calendar needs to draw one master's days."""
    specialist_id: int
    work: list[WorkScheduleOut]
    blocks: list[BlockSlotOut]
    exceptions: list[ScheduleExceptionOut]
