from typing import Optional, Dict, Any
from pydantic import ConfigDict, BaseModel, EmailStr, Field, field_validator
from app.schemas.limits import Language
from typing import Literal
from app.schemas.datetimes import UtcDatetime
from app.schemas.errors import invalid
from app.schemas.base import InputModel
class UserPreferencesBase(BaseModel):
    timezone: Optional[str] = Field(None, description="Time zone, e.g. Europe/Prague")
    date_format: Optional[str] = Field("DD/MM/YYYY", description="Date format: DD/MM/YYYY, MM/DD/YYYY, YYYY-MM-DD")
    time_format: Optional[str] = Field("24h", description="Time format: 24h, 12h")
    email_notifications: bool = Field(True, description="Email notifications")
    push_notifications: bool = Field(True, description="Push notifications")
    notification_email: Optional[str] = Field(None, description="Alternative email for notifications")
    theme: str = Field("light", description="Theme: light, dark, system")
    auto_save_enabled: bool = Field(True, description="Autosave forms")
    auto_save_interval: int = Field(30, ge=5, le=300, description="Autosave interval, seconds")
    export_format: Optional[str] = Field("csv", description="Export format: csv, excel, json")
    language: Optional[str] = Field(None, description="UI language (en, ru, cs, pl, de) - e-mails to this user use it")
class UserPreferencesUpdate(InputModel):
    # same values the Out model accepts - otherwise garbage got saved and then blew up the response
    timezone: Optional[str] = Field(None, max_length=64)
    date_format: Optional[Literal["DD/MM/YYYY", "MM/DD/YYYY", "YYYY-MM-DD"]] = None
    time_format: Optional[Literal["24h", "12h"]] = None
    email_notifications: Optional[bool] = None
    push_notifications: Optional[bool] = None
    notification_email: Optional[EmailStr] = None
    theme: Optional[Literal["light", "dark", "system"]] = None
    auto_save_enabled: Optional[bool] = None
    auto_save_interval: Optional[int] = Field(None, ge=5, le=300)
    export_format: Optional[Literal["csv", "excel", "json"]] = None
    language: Optional[Language] = None
    additional_settings: Optional[Dict[str, Any]] = None
    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, v):
        if v is None:
            return v
        from zoneinfo import ZoneInfo
        try:
            ZoneInfo(v)
        except Exception:
            raise invalid("invalid_timezone", "Unknown timezone, use an IANA name like Europe/Prague")
        return v
class UserPreferencesOut(UserPreferencesBase):
    id: int
    user_id: int
    created_at: UtcDatetime
    updated_at: UtcDatetime
    model_config = ConfigDict(from_attributes=True)
