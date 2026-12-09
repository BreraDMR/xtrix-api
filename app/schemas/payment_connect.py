from pydantic import BaseModel


class PaymentConnectStatusOut(BaseModel):
    # false: client deposits through Stripe are not offered on this server
    available: bool
    connected: bool
    charges_enabled: bool
    payouts_enabled: bool
    details_submitted: bool


class PaymentConnectLinkOut(BaseModel):
    url: str
