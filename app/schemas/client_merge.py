from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict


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
