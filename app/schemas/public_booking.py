"""Public booking contracts.

Everything here is anonymous: the slug is the only tenant key, and every field is an
explicit allowlist entry. Internal ids, staff contacts, buffers and billing stay out.
"""
import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, Optional

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from app.api.core.booking_slug import normalize_slug
from app.schemas.base import InputModel
from app.schemas.client_field import PublicClientFieldOut
from app.schemas.datetimes import UtcDatetime
from app.schemas.errors import invalid
from app.schemas.limits import LongText, ShortText
from app.schemas.service_payment import PublicPaymentOut


def _checked_slug(value: str) -> str:
    if not (3 <= len(value) <= 64) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
        raise invalid(
            "invalid_slug",
            "Use 3-64 lowercase letters, digits and single hyphens",
        )
    return value


PublicSlug = Annotated[str, BeforeValidator(normalize_slug), AfterValidator(_checked_slug)]


class PublicAnalyticsOut(BaseModel):
    """I5: the salon's own trackers; the page loads them only after the visitor agrees."""
    ga4_id: Optional[str] = None
    meta_pixel_id: Optional[str] = None


class PublicBusinessOut(BaseModel):
    """The salon card a guest sees. No business id, no staff contacts, no policy internals."""
    slug: str
    name: str
    business_type: str
    address: Optional[ShortText] = None
    phone: Optional[ShortText] = None
    email: Optional[ShortText] = None
    description: Optional[LongText] = None
    currency: str
    timezone: str
    deposit_type: Literal["none", "fixed", "percentage"] = "none"
    deposit_value: float = 0
    deposit_hold_minutes: int = 30
    # XT-1165: online cancel / move closes this many hours before the visit; shown before the guest confirms
    cancel_window_hours: int = 24
    # the salon's own fields the form asks (D1.4)
    fields: list[PublicClientFieldOut] = []
    # I5: null - the salon tracks nothing on this page
    analytics: Optional[PublicAnalyticsOut] = None


class PublicBookingSettingsOut(BaseModel):
    slug: str
    is_enabled: bool
    has_bookable_service: bool
    has_schedule: bool
    first_free_day: Optional[date] = Field(
        None,
        description="First salon-local day in the next 14 days (within the booking horizon) when a guest "
        "could book some public service; null when the link would show no free time",
    )
    guest_emails_on: bool = Field(
        False, description="Guests get a confirmation and a reminder by e-mail; off until the salon turns messages on")
    deposit_type: Literal["none", "fixed", "percentage"] = "none"
    deposit_value: float = 0
    deposit_hold_minutes: int = 30
    payments_available: bool = False
    model_config = ConfigDict(from_attributes=True)


class PublicBookingSettingsUpdate(InputModel):
    slug: Optional[PublicSlug] = None
    is_enabled: Optional[bool] = None
    deposit_type: Optional[Literal["none", "fixed", "percentage"]] = None
    deposit_value: Optional[float] = Field(None, ge=0, le=1000000)
    deposit_hold_minutes: Optional[int] = Field(None, ge=5, le=1440)

    @field_validator("is_enabled")
    @classmethod
    def enabled_not_null(cls, value):
        if value is None:
            raise invalid("invalid_choice", "is_enabled cannot be null")
        return value

    @field_validator("deposit_value", "deposit_hold_minutes", "deposit_type")
    @classmethod
    def deposit_not_null(cls, value):
        if value is None:
            raise invalid("invalid_choice", "Deposit fields cannot be null")
        return value

    @model_validator(mode="after")
    def deposit_policy(self):
        if self.deposit_type == "percentage" and (self.deposit_value or 0) > 100:
            raise invalid("deposit_invalid", "A percentage deposit cannot exceed 100%")
        if self.deposit_type == "fixed" and self.deposit_value is not None and self.deposit_value <= 0:
            raise invalid("deposit_invalid", "A fixed deposit must be greater than zero")
        return self


class PublicServiceOut(BaseModel):
    id: int
    name: str
    category: Optional[str] = Field(None, description="Free-text group the salon put the service in; null when none")
    description: Optional[str] = None
    duration_minutes: int
    price: Optional[float] = None


class PublicStaffOut(BaseModel):
    id: int
    full_name: str
    position: Optional[str] = None


class PublicSlotOut(BaseModel):
    start: UtcDatetime
    staff_id: int
    staff_ids: Optional[list[int]] = Field(
        None, description="With a master per item: who would do each item of the chain, in order",
    )


class PublicDaySlotsOut(BaseModel):
    date: date
    slots: list[PublicSlotOut]


class PublicSlotsOut(BaseModel):
    timezone: str
    days: list[PublicDaySlotsOut]


class PublicBookingCreate(InputModel):
    """Only what a guest may choose. Price, status, payment and tenant ids come from the server."""
    model_config = ConfigDict(extra="forbid")

    service_id: Optional[int] = Field(None, gt=0)
    service_ids: Optional[list[int]] = Field(
        None, min_length=1, max_length=20,
        description="Ordered services for a chain; use service_id for a single booking",
    )
    staff_id: Optional[int] = Field(
        None, gt=0,
        description="The chosen master. Leave it out with service_id to take any free master; chains need one",
    )
    staff_ids: Optional[list[Optional[int]]] = Field(
        None, min_length=1, max_length=20,
        description="A master per item of service_ids (null: any master who does that service); replaces staff_id",
    )
    parallel: Optional[list[bool]] = Field(
        None, min_length=1, max_length=20,
        description="Per item of service_ids: runs together with the item before it (four hands); needs staff_ids",
    )
    start: UtcDatetime
    full_name: str = Field(..., min_length=1, max_length=255)
    phone: Optional[str] = Field(None, max_length=50)
    email: Optional[EmailStr] = None
    marketing_consent: bool = False
    processing_consent: bool
    fields: Optional[dict[str, Any]] = Field(
        None, max_length=50, description="Answers to the salon's booking fields: field id -> value",
    )
    client_request_id: str = Field(
        ...,
        min_length=8,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="A retry key generated by the booking form",
    )
    # I5: the utm_* of the booking link, kept with the visit for the source report
    utm_source: Optional[str] = Field(None, max_length=100)
    utm_medium: Optional[str] = Field(None, max_length=100)
    utm_campaign: Optional[str] = Field(None, max_length=100)

    @field_validator("utm_source", "utm_medium", "utm_campaign")
    @classmethod
    def clean_utm(cls, value):
        value = (value or "").strip()
        return value or None

    @field_validator("phone", mode="before")
    @classmethod
    def clean_phone(cls, value):
        if value is None or value == "":
            return None
        from app.api.core.security import validate_phone

        cleaned = re.sub(r"[\s\-\(\)\.]", "", str(value))
        is_valid, message = validate_phone(cleaned)
        if not is_valid:
            raise invalid("invalid_phone", message)
        return cleaned

    @field_validator("email")
    @classmethod
    def clean_email(cls, value):
        return str(value).strip().lower() if value is not None else None

    @field_validator("marketing_consent", "processing_consent", mode="before")
    @classmethod
    def consent_is_bool(cls, value):
        if not isinstance(value, bool):
            raise invalid("invalid_consent", "Consent must be true or false")
        return value

    @model_validator(mode="after")
    def contact_and_consents(self):
        if bool(self.service_id) == bool(self.service_ids):
            raise invalid(
                "service_choice",
                "Provide either service_id or service_ids",
            )
        if self.service_ids and any(service_id <= 0 for service_id in self.service_ids):
            raise invalid("invalid_service", "Service ids must be positive")
        if self.staff_ids is not None:
            # a master per item: only for a chain, one entry per service, instead of staff_id
            if not self.service_ids or len(self.staff_ids) != len(self.service_ids) or self.staff_id is not None:
                raise invalid("staff_choice", "Give staff_ids one entry per item of service_ids, without staff_id")
            if any(staff_id is not None and staff_id <= 0 for staff_id in self.staff_ids):
                raise invalid("staff_choice", "Master ids must be positive")
        elif self.service_ids and self.staff_id is None:
            # a chain without staff_ids runs with one master, picked from the chain slots
            raise invalid("staff_required", "Choose a master for a chain of services")
        if self.parallel is not None:
            if self.staff_ids is None or len(self.parallel) != len(self.staff_ids) or self.parallel[0]:
                raise invalid("staff_choice", "parallel needs staff_ids, one flag per item, and not on the first")
            group: list[int] = []
            for staff_id, together in zip(self.staff_ids, self.parallel):
                group = group if together else []
                if staff_id is not None and staff_id in group:
                    raise invalid("staff_choice", "One master can't do two services at the same time")
                if staff_id is not None:
                    group.append(staff_id)
        if any(ord(char) < 32 or ord(char) == 127 for char in self.full_name):
            raise invalid("invalid_name", "The name can't contain line breaks or control characters")
        # a phone, an email or both - the salon needs at least one way to reach the guest
        if not self.phone and not self.email:
            raise invalid(
                "contact_choice",
                "Provide a phone number, an email or both",
            )
        if not self.processing_consent:
            raise invalid(
                "processing_consent_required",
                "Confirm that the booking data may be processed",
            )
        return self


class PublicBookingItemOut(BaseModel):
    service_id: Optional[int] = None
    service_name: Optional[str] = None
    staff_id: Optional[int] = None
    start: UtcDatetime
    end: UtcDatetime
    price: Optional[float] = None


class PublicBookingOut(BaseModel):
    id: int
    start: UtcDatetime
    end: UtcDatetime
    service_name: str
    staff_id: int
    staff_name: str
    price: Optional[float] = None
    currency: str
    status: str
    timezone: str
    items: list[PublicBookingItemOut] = Field(default_factory=list)
    payment: Optional[PublicPaymentOut] = Field(
        None,
        description="Deposit required before the slot is confirmed; absent when the salon takes payment on site",
    )
    manage_token: Optional[str] = Field(
        None,
        description="One-time management token for this booking; put it in a link fragment and never log it",
    )
    confirmation_email: bool = Field(False, description="A confirmation e-mail to the guest is on its way")


class PublicBankPaymentOut(BaseModel):
    """R21: pay the salon by bank transfer - its IBAN, what is left to pay and the visit number as the variable symbol."""
    iban: str
    amount: Decimal
    currency: str
    variable_symbol: str
    spd: str = Field(..., description="The text the QR code carries: SPD 1.0, or EPC for euro accounts outside CZ (W44)")
    # W44: "spd" - Czech QR platba with the variable symbol; "epc" - GiroCode with the visit number as the transfer text
    qr_format: Literal["spd", "epc"] = "spd"
    qr_png_base64: Optional[str] = Field(None, description="the QR code as a PNG; null when the server cannot draw it")


class PublicBookingManageOut(BaseModel):
    booking_id: int
    business_name: str
    business_phone: Optional[str] = None
    business_address: Optional[str] = None
    service_name: str
    staff_name: str
    start: UtcDatetime
    end: UtcDatetime
    timezone: str
    status: str
    price: Optional[float] = None
    currency: Optional[str] = None
    token_expires_at: UtcDatetime
    confirmed_at: Optional[UtcDatetime] = None
    # the salon has a working Telegram bot: the page may offer POST /public/booking-management/telegram
    telegram_available: bool = False
    # R5: online cancel and reschedule close this many hours before the visit; 0 - when it starts
    cancel_window_hours: int = 24
    # XT-1166: false while the salon is read-only (its subscription just ran out) - no online changes then
    changes_available: bool = True
    # R21: null when the salon gave no IBAN, nothing is left to pay or the currency has no QR payment
    bank_payment: Optional[PublicBankPaymentOut] = None


class PublicBookingRescheduleIn(InputModel):
    model_config = ConfigDict(extra="forbid")

    start: UtcDatetime


class PublicTelegramLinkOut(BaseModel):
    # https://t.me/<salon bot>?start=<one-time token>, valid for a week
    url: str


class PublicFunnelStep(InputModel):
    """R20: a step on the booking page; the booking itself is counted by the server."""
    step: Literal["opened", "service", "time"]
    source: Optional[str] = Field(None, max_length=100, description="utm_source of the link")
