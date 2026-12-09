from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from pydantic import Field as PydField

from app.schemas.datetimes import UtcDatetime


class DuplicateClientOut(BaseModel):
    id: int
    full_name: str
    contact_phone: Optional[str] = None
    contact_email: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


class DuplicateGroupOut(BaseModel):
    reason: Literal["phone", "email", "name_birthday"]
    clients: List[DuplicateClientOut]


class MergeMoveOut(BaseModel):
    area: str
    count: int


class MergePreviewOut(BaseModel):
    keep: DuplicateClientOut
    merge: DuplicateClientOut
    moves: List[MergeMoveOut]
    tags_after: List[str]
    contacts_to_add: List[str]
    keep_card_shared: bool
    merge_card_shared: bool


class ClientMergeIn(BaseModel):
    keep: int = Field(..., ge=1, description="The card that stays")
    merge: int = Field(..., ge=1, description="The duplicate merged into it")
    model_config = ConfigDict(extra="forbid")


class ClientMergeOut(BaseModel):
    id: int
    keep_id: Optional[int] = None
    merge_id: Optional[int] = None
    moved: List[MergeMoveOut]
    left: List[MergeMoveOut] = PydField(default_factory=list,
                                        description="Rows that stayed with the duplicate: the kept card has its own")
    created_at: UtcDatetime
    undone_at: Optional[UtcDatetime] = None
