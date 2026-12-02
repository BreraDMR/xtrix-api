from pydantic import BaseModel, Field

from app.schemas.base import InputModel


class FeatureStateOut(BaseModel):
    key: str
    enabled: bool = Field(..., description="On for this salon right now, including everything it requires")
    default: bool = Field(..., description="What a salon gets before the owner touches the switch")
    requires: list[str] = Field(default_factory=list, description="Features that must be on for this one to work")
    paid: bool = False


class FeatureSwitchIn(InputModel):
    enabled: bool
