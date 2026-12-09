from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.base import InputModel
from app.schemas.client_profile import MAX_TAGS, ClientTag, clean_tag
from app.schemas.client_segment import ClientSegmentFilters
from app.schemas.errors import invalid

# the web's tint tokens
TagColor = Literal["amber", "blue", "green", "pink", "red"]
MAX_BULK_CLIENTS = 500


class ClientTagOut(BaseModel):
    name: str
    color: Optional[TagColor] = None
    clients: int = Field(..., description="Clients with this tag among those the user can see")


class ClientTagColorIn(InputModel):
    name: ClientTag
    color: Optional[TagColor] = Field(..., description="null clears the colour")
    model_config = ConfigDict(extra="forbid")

    @field_validator("name")
    @classmethod
    def _clean(cls, value: str) -> str:
        return clean_tag(value)


class ClientTagRenameIn(InputModel):
    name: ClientTag
    new_name: ClientTag
    model_config = ConfigDict(extra="forbid")

    @field_validator("name", "new_name")
    @classmethod
    def _clean(cls, value: str) -> str:
        return clean_tag(value)


class ClientTagRemoveIn(InputModel):
    name: ClientTag
    model_config = ConfigDict(extra="forbid")

    @field_validator("name")
    @classmethod
    def _clean(cls, value: str) -> str:
        return clean_tag(value)


class ClientTagApplyIn(InputModel):
    """Either the ticked clients or everyone the list's filters match (a segment, D4) - never both."""
    client_ids: Optional[List[int]] = Field(None, min_length=1, max_length=MAX_BULK_CLIENTS)
    filters: Optional[ClientSegmentFilters] = None
    add: List[ClientTag] = Field(default_factory=list, max_length=MAX_TAGS)
    remove: List[ClientTag] = Field(default_factory=list, max_length=MAX_TAGS)
    model_config = ConfigDict(extra="forbid")

    @field_validator("add", "remove")
    @classmethod
    def _clean_all(cls, value: List[str]) -> List[str]:
        return [clean_tag(item) for item in value]

    @model_validator(mode="after")
    def _one_target(self):
        if (self.client_ids is None) == (self.filters is None):
            raise invalid("client_tags_target", "Send either client_ids or filters")
        return self


class ClientTagChangedOut(BaseModel):
    changed: int
