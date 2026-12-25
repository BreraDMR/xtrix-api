from datetime import date, datetime
from typing import List, Literal, Optional
from app.schemas.limits import LongText, Money, ShortText
from pydantic import AliasChoices, AliasPath, ConfigDict, BaseModel, Field, field_validator
from app.api.core.clock import utcnow
from app.schemas.datetimes import UtcDatetime
from app.schemas.errors import invalid, invalid_choice
from app.schemas.base import InputModel
# no_show = the client didn't come to a visit that had started; it's set on an existing visit only
VISIT_STATUSES = ("planned", "completed", "cancelled", "in_progress", "no_show")
# how a visit was paid; "transfer" is a bank transfer, as for expenses, sales and money accounts
VISIT_PAYMENT_METHODS = ("card", "cash", "transfer", "other")
class UsedProduct(InputModel):
    product_id: int
    quantity: float = Field(..., gt=0)
class VisitItemIn(InputModel):
    """One service in a chain. Price, duration and time are snapshotted by the server."""
    service_id: int = Field(..., gt=0)
    specialist_id: Optional[int] = Field(None, gt=0)
    parallel: bool = Field(False, description="Runs together with the item before it, with another master")
class VisitItemOut(BaseModel):
    id: int
    position: int
    service_id: Optional[int] = None
    specialist_id: Optional[int] = None
    service_name: Optional[str] = None
    price: Optional[float] = None
    duration_minutes: int
    parallel: bool = False
    date_start: UtcDatetime
    date_end: UtcDatetime
    model_config = ConfigDict(from_attributes=True)
class VisitBase(BaseModel):
    client_id: int
    specialist_id: int
    service_id: Optional[int] = None
    date_start: UtcDatetime
    date_end: Optional[UtcDatetime] = None
    service_name: Optional[ShortText] = None
    note: Optional[LongText] = None
    photo_url: Optional[str] = Field(None, max_length=2048)
    price: Optional[Money] = None
    status: Optional[str] = Field("planned", description="planned|completed|cancelled|in_progress|no_show")
    payment_method: Optional[str] = Field(None, description="Payment method: card|cash|transfer|other")
    used_products: Optional[List[UsedProduct]] = Field(None, description="Products used")
    @field_validator('status')
    @classmethod
    def validate_status(cls, v):
        if v is not None and v not in VISIT_STATUSES:
            raise invalid_choice(list(VISIT_STATUSES), "Status")
        return v
    @field_validator('payment_method')
    @classmethod
    def validate_payment_method(cls, v):
        if v is not None and v not in VISIT_PAYMENT_METHODS:
            raise invalid_choice(list(VISIT_PAYMENT_METHODS), "Payment method")
        return v
class VisitCreate(InputModel, VisitBase):
    items: Optional[List[VisitItemIn]] = Field(
        None, max_length=20, description="Ordered services; price and end are computed"
    )
    client_request_id: Optional[str] = Field(
        None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$",
        description="One per form submit; sending it again returns the visit it already made",
    )
    @field_validator('status')
    @classmethod
    def no_show_only_on_existing(cls, v):
        # a no-show is about a booking that existed; marking one goes through PUT
        if v == "no_show":
            raise invalid_choice(["planned", "completed", "cancelled", "in_progress"], "Status")
        return v
    # input only - VisitOut shouldn't re-check stored rows. No 15-minute floor any more: a visit is
    # as long as its service, and services can be 1-1440 minutes
    @field_validator('items')
    @classmethod
    def items_not_empty(cls, value):
        if value is not None and not value:
            raise invalid("items_required", "A visit needs at least one service")
        return value
    @field_validator('date_end')
    @classmethod
    def validate_date_end(cls, v, info):
        if v is not None and isinstance(info.data.get('date_start'), datetime):
            from app.api.core.date_validation import validate_datetime_range
            is_valid, error_msg = validate_datetime_range(info.data['date_start'], v, max_duration_hours=24)
            if not is_valid:
                raise invalid("invalid_time_range", error_msg)
        return v
    @field_validator('date_start')
    @classmethod
    def validate_date_start(cls, v):
        from datetime import datetime, timedelta, timezone
        if isinstance(v, datetime):
            if v.tzinfo is not None:
                now = datetime.now(timezone.utc)
                if v.tzinfo != timezone.utc:
                    v_utc = v.astimezone(timezone.utc)
                else:
                    v_utc = v
            else:
                now = utcnow()
                v_utc = v
            if v_utc < now - timedelta(days=365):
                pass
        return v
class VisitUpdate(InputModel):
    date_start: Optional[UtcDatetime] = None
    date_end: Optional[UtcDatetime] = None
    service_id: Optional[int] = None
    specialist_id: Optional[int] = Field(None, description="The visit's new master; a multi-service visit changes "
                                         "its masters through items")
    client_id: Optional[int] = Field(None, description="Only the visit's own client: another one is refused (409)")
    items: Optional[List[VisitItemIn]] = Field(None, max_length=20)
    @field_validator('items')
    @classmethod
    def items_not_empty(cls, value):
        if value is not None and not value:
            raise invalid("items_required", "A visit needs at least one service")
        return value
    service_name: Optional[ShortText] = None
    note: Optional[LongText] = None
    photo_url: Optional[str] = Field(None, max_length=2048)
    price: Optional[Money] = None
    status: Optional[str] = Field(None, description="planned|completed|cancelled|in_progress|no_show; "
                                  "no_show only once the visit has started")
    late_cancel: Optional[bool] = Field(None, description="Only for cancelled visits; left out = decided by the "
                                        "salon's cancellation window when the visit gets cancelled")
    payment_method: Optional[str] = Field(None, description="Payment method: card|cash|transfer|other")
    @field_validator('date_end')
    @classmethod
    def validate_date_end(cls, v, info):
        if v is not None and 'date_start' in info.data and info.data['date_start'] is not None:
            from app.api.core.date_validation import validate_datetime_range
            is_valid, error_msg = validate_datetime_range(info.data['date_start'], v, max_duration_hours=24)
            if not is_valid:
                raise invalid("invalid_time_range", error_msg)
        return v
    @field_validator('status')
    @classmethod
    def validate_status(cls, v):
        if v is not None and v not in VISIT_STATUSES:
            raise invalid_choice(list(VISIT_STATUSES), "Status")
        return v
    @field_validator('payment_method')
    @classmethod
    def validate_payment_method(cls, v, info):
        if v is not None and v not in VISIT_PAYMENT_METHODS:
            raise invalid_choice(list(VISIT_PAYMENT_METHODS), "Payment method")
        status = info.data.get('status') if 'status' in info.data else None
        price = info.data.get('price') if 'price' in info.data else None
        if status == 'completed' and price and price > 0:
            if not v or v not in VISIT_PAYMENT_METHODS:
                raise invalid("payment_method_required", "Payment method is required for completed visits with price")
        return v
class VisitOut(VisitBase):
    tip_amount: Optional[Money] = Field(None, description="The tip of the visit (XT-1173); hidden like the price")
    loyalty_warning: Optional[str] = Field(None, description="Localized result warning; check bonus history before retrying")
    client_name: Optional[str] = Field(default=None, validation_alias=AliasChoices("client_name", AliasPath("client", "full_name")))
    specialist_name: Optional[str] = Field(default=None, description="The visit's master (W41)",
                                           validation_alias=AliasChoices("specialist_name", AliasPath("specialist", "full_name")))
    id: int
    created_at: UtcDatetime
    client_confirmed_at: Optional[UtcDatetime] = None
    late_cancel: bool = Field(False, description="Cancelled inside the salon's cancellation window")
    series_id: Optional[int] = Field(None, description="The recurring series this visit was booked in (H1)")
    items: List[VisitItemOut] = Field(default_factory=list)
    model_config = ConfigDict(from_attributes=True)


class VisitSeriesIn(InputModel):
    """H1: book the same visit again and again - every `interval` days or weeks, `count` times in all."""
    visit: VisitCreate
    every: Literal["day", "week"] = "week"
    interval: int = Field(1, ge=1, le=12)
    count: int = Field(..., ge=2, le=52)


class VisitDayCountOut(BaseModel):
    day: date = Field(..., description="A day in the salon's time zone")
    count: int


class SeriesSkipOut(BaseModel):
    date_start: UtcDatetime
    code: str


class VisitSeriesOut(BaseModel):
    series_id: int
    created: List[int]
    skipped: List[SeriesSkipOut]


class SeriesVisitOut(BaseModel):
    id: int
    date_start: UtcDatetime
    status: Optional[str] = None


class VisitSeriesShowOut(BaseModel):
    id: int
    every: str
    interval: int
    count: int
    visits: List[SeriesVisitOut]


class SeriesCancelIn(InputModel):
    from_visit_id: Optional[int] = Field(None, ge=1, description="This visit and the following; default: from now")


class SeriesCancelOut(BaseModel):
    cancelled: List[int]
