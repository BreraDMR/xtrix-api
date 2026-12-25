from pydantic import ConfigDict, BaseModel
from typing import Optional
from app.schemas.datetimes import UtcDatetime
class RefreshTokenCreate(BaseModel):
    token: str
    user_id: int
    expires_at: UtcDatetime
    device: Optional[str] = None
    device_hash: Optional[str] = None
    signed_in_at: Optional[UtcDatetime] = None
class RefreshTokenOut(BaseModel):
    id: int
    token: str
    user_id: int
    expires_at: UtcDatetime
    is_revoked: bool
    created_at: UtcDatetime
    revoked_at: Optional[UtcDatetime] = None
    model_config = ConfigDict(from_attributes=True)
class TokenRefresh(BaseModel):
    refresh_token: str
class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class SessionOut(BaseModel):
    id: int
    device: Optional[str] = None
    signed_in_at: UtcDatetime
    last_active_at: UtcDatetime
    current: bool = False
