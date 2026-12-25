from typing import Optional
from pydantic import ConfigDict, BaseModel, Field
from app.schemas.datetimes import UtcDatetime
from app.schemas.base import InputModel
class SubscriptionBase(BaseModel):
    user_id: int
    plan_id: int
    provider: Optional[str] = None
    external_id: Optional[str] = None
    status: Optional[str] = "active"
    current_period_end: Optional[UtcDatetime] = None
    is_trial: bool = False
    trial_start: Optional[UtcDatetime] = None
    trial_end: Optional[UtcDatetime] = None
    cancel_at_period_end: bool = False
    cancelled_at: Optional[UtcDatetime] = None
    reactivated_at: Optional[UtcDatetime] = None
    last_transaction_id: Optional[int] = None
class SubscriptionCreate(InputModel, SubscriptionBase):
    pass
class SubscriptionUpdate(BaseModel):
    status: Optional[str] = None
    current_period_end: Optional[UtcDatetime] = None
    external_id: Optional[str] = None
    cancel_at_period_end: Optional[bool] = None
    cancelled_at: Optional[UtcDatetime] = None
    reactivated_at: Optional[UtcDatetime] = None
    last_transaction_id: Optional[int] = None
class SubscriptionOut(SubscriptionBase):
    id: int
    offer_code: Optional[str] = Field(None, description="Set when bought with an offer code; such a plan is not changed in place (XT-1197)")
    created_at: UtcDatetime
    model_config = ConfigDict(from_attributes=True)
class SubscriptionCancelRequest(InputModel):
    cancel_at_period_end: bool = Field(default=True, description="Cancel at end of current period (true) or immediately (false)")
class SubscriptionReactivateRequest(InputModel):
    plan_id: Optional[int] = Field(None, description="Optional: change plan when reactivating")


class SubscriptionChangePlanRequest(InputModel):
    plan_id: int = Field(..., ge=1, description="The paid plan to move the card subscription to (XT-1158)")


class BillingPortalOut(BaseModel):
    """A one-time link to Stripe's customer portal: change or remove the card, see Stripe invoices."""
    url: str
