"""K1: what the "Messaging" tab shows - every kind of message Xtrix sends, through which channels, and what it costs.

Messages are paid at cost, separately from the subscription (decisions 21.11 and 06.12). Today the salon connects
its own provider account (Twilio for WhatsApp, BulkGate for SMS) and the provider bills it directly; Xtrix adds
nothing. Costs are the providers' published prices per message (plan/PLAN.md, "Message cost"), as ranges where the
provider's price depends on the network or volume.
"""
from decimal import Decimal

from app.schemas.messaging_catalog import (
    MessageChannelOut,
    MessageKindOut,
    MessageUnitCostOut,
    MessagingCatalogOut,
    ProviderFeeOut,
)

MESSAGING_CATALOG_VERSION = "2026-12-k1"


def _cost(country: str, currency: str, price_from: str, price_to: str | None = None,
          purpose: str | None = None) -> MessageUnitCostOut:
    return MessageUnitCostOut(country=country, currency=currency, purpose=purpose,
                              price_from=Decimal(price_from), price_to=Decimal(price_to or price_from))


_CHANNELS = (
    MessageChannelOut(channel="email", billing="included", provider=None),
    MessageChannelOut(channel="telegram", billing="included", provider=None),
    # Meta's per-message price for utility (service) templates from 01.10.2026; answers inside the 24-hour window
    # after the client wrote are free on Meta's side. Twilio adds its own fee per message.
    MessageChannelOut(
        channel="whatsapp", billing="provider_account", provider="twilio",
        unit_costs=[
            _cost("CZ", "EUR", "0.0175", purpose="service"),
            _cost("PL", "EUR", "0.0101", purpose="service"),
            _cost("DE", "EUR", "0.0456", purpose="service"),
        ],
        provider_fee=ProviderFeeOut(price=Decimal("0.005"), currency="USD"),
    ),
    MessageChannelOut(
        channel="sms", billing="provider_account", provider="bulkgate",
        unit_costs=[
            _cost("CZ", "CZK", "0.90", "1.10"),
            _cost("PL", "PLN", "0.11", "0.17"),
            _cost("DE", "EUR", "0.073", "0.10"),
        ],
    ),
)

_KINDS = (
    MessageKindOut(kind="booking_created", purpose="service", channels=["email", "telegram", "whatsapp", "sms"]),
    MessageKindOut(kind="booking_reminder", purpose="service", channels=["email", "telegram", "whatsapp", "sms"]),
    MessageKindOut(kind="booking_changed", purpose="service", channels=["email", "telegram", "whatsapp", "sms"]),
    MessageKindOut(kind="booking_cancelled", purpose="service", channels=["email", "telegram", "whatsapp", "sms"]),
    MessageKindOut(kind="waitlist_offer", purpose="service", channels=["email", "telegram", "sms"]),
    MessageKindOut(kind="client_portal_login", purpose="service", channels=["email"]),
    MessageKindOut(kind="chat_reply", purpose="service", channels=["telegram", "whatsapp", "sms"]),
    MessageKindOut(kind="campaign", purpose="marketing", channels=["email", "telegram"]),
)


def get_messaging_catalog() -> MessagingCatalogOut:
    return MessagingCatalogOut(version=MESSAGING_CATALOG_VERSION, channels=list(_CHANNELS), kinds=list(_KINDS))
