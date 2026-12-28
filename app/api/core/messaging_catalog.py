"""K1: what the "Messaging" tab shows - every kind of message Xtrix sends, through which channels, and what it costs.

Messages are paid separately from the subscription. For WhatsApp the salon connects its own provider account and the
provider bills it directly, Xtrix adds nothing (decisions 21.11 and 06.12); its costs are the provider's published
prices per message. SMS are sold by Xtrix in packs (XT-1230): the range is our price for one SMS in the largest and
the smallest pack. A salon may still connect an SMS account of its own instead.
"""
from decimal import Decimal

from app.api.core.sms_packs import PACKS
from app.schemas.messaging_catalog import (
    MessageChannelOut,
    MessageKindOut,
    MessageUnitCostOut,
    MessagingCatalogOut,
    ProviderFeeOut,
)

MESSAGING_CATALOG_VERSION = "2026-12-sms-packs"


def _cost(country: str, currency: str, price_from: str, price_to: str | None = None,
          purpose: str | None = None) -> MessageUnitCostOut:
    return MessageUnitCostOut(country=country, currency=currency, purpose=purpose,
                              price_from=Decimal(price_from), price_to=Decimal(price_to or price_from))


_SMS_PRICES = [(pack.price / pack.parts).quantize(Decimal("0.01")) for pack in PACKS]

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
        channel="sms", billing="prepaid_packs", provider=None,
        unit_costs=[_cost("CZ", "CZK", str(min(_SMS_PRICES)), str(max(_SMS_PRICES)))],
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
