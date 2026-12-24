"""R22: the salon's read-only API keys, its webhooks and what a key reads."""
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.core.salon_webhooks import EVENTS, url_problem
from app.schemas.base import InputModel
from app.schemas.datetimes import UtcDatetime
from app.schemas.errors import invalid

WebhookEvent = Literal["visit.created", "visit.updated", "visit.cancelled"]


class ApiKeyCreate(InputModel):
    name: str = Field(..., min_length=1, max_length=60, description="What the key is for, e.g. the app it goes to")


class ApiKeyOut(BaseModel):
    id: int
    name: str
    prefix: str = Field(..., description="First characters of the key, to tell keys apart")
    created_at: UtcDatetime
    last_used_at: Optional[UtcDatetime] = None
    model_config = ConfigDict(from_attributes=True)


class ApiKeyIssuedOut(ApiKeyOut):
    key: str = Field(..., description="The key itself - shown only now; send it as the X-Api-Key header")


class WebhookCreate(InputModel):
    url: str = Field(..., min_length=10, max_length=500, description="Public https:// address")
    events: list[WebhookEvent] = Field(default_factory=lambda: list(EVENTS), min_length=1, max_length=3)

    @field_validator("url")
    @classmethod
    def public_https(cls, v):
        problem = url_problem(v.strip())
        if problem:
            raise invalid("webhook_url_invalid", "The webhook URL must be a public https:// address")
        return v.strip()

    @field_validator("events")
    @classmethod
    def unique_events(cls, v):
        return [one for one in EVENTS if one in v]


class WebhookOut(BaseModel):
    id: int
    url: str
    events: list[str]
    is_active: bool
    created_at: UtcDatetime
    last_status: Optional[str] = None
    last_error: Optional[str] = None
    last_attempt_at: Optional[UtcDatetime] = None
    model_config = ConfigDict(from_attributes=True)


class WebhookCreatedOut(WebhookOut):
    secret: str = Field(..., description="Signs every delivery (X-Xtrix-Signature) - shown only now")


class IntegrationClient(BaseModel):
    id: int
    full_name: str
    phone: Optional[str] = None
    email: Optional[str] = None
    created_at: Optional[UtcDatetime] = None


class IntegrationService(BaseModel):
    id: int
    name: str
    category: Optional[str] = None
    duration_minutes: Optional[int] = None
    price: Optional[Decimal] = None
    is_active: bool = True


class IntegrationVisit(BaseModel):
    id: int
    client_id: int
    specialist_id: int
    service_id: Optional[int] = None
    service_name: Optional[str] = None
    start: UtcDatetime
    end: Optional[UtcDatetime] = None
    status: str
    price: Optional[Decimal] = None
    currency: Optional[str] = None
    client_confirmed_at: Optional[UtcDatetime] = None


class IntegrationPage(BaseModel):
    total: int
    limit: int
    offset: int


class IntegrationClientsOut(IntegrationPage):
    items: list[IntegrationClient]


class IntegrationServicesOut(IntegrationPage):
    items: list[IntegrationService]


class IntegrationVisitsOut(IntegrationPage):
    items: list[IntegrationVisit]
