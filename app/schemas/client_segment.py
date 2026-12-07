from typing import Literal, get_args

from pydantic import BaseModel, Field

from app.api.core.client_segments import SEGMENTS

ClientSegmentKey = Literal["new", "returning", "lost", "sleeping", "no_next_visit", "birthday_week", "vip", "no_show"]
assert get_args(ClientSegmentKey) == SEGMENTS


class ClientSegmentCountOut(BaseModel):
    key: ClientSegmentKey
    clients: int = Field(..., description="Clients in the segment among those the user can see")
