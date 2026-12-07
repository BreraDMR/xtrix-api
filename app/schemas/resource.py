from pydantic import BaseModel, ConfigDict, Field

from app.schemas.base import InputModel


class ResourceIn(InputModel):
    name: str = Field(..., min_length=1, max_length=80)
    quantity: int = Field(1, ge=1, le=100, description="How many visits may use it at once")
    service_ids: list[int] = Field(default_factory=list, max_length=500,
                                   description="Services that take one unit for the time of their item")


class ResourceOut(BaseModel):
    id: int
    name: str
    quantity: int
    service_ids: list[int]
    model_config = ConfigDict(from_attributes=True)
