"""Payment provider boundary for guest deposits.

The sandbox adapter signs events with an HMAC and redirects to our own checkout screen, so the
full webhook and state-machine path runs without a merchant account or money. The Stripe Connect
adapter (G3) takes the deposit with Stripe Checkout for the salon's own connected account, test
keys only. Live providers are blocked by D04 and by the production settings validator.
"""
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional
from urllib.parse import quote

import stripe

from app.api.core.config import settings


class PaymentProviderError(Exception):
    """The provider refused or failed a checkout call; nothing was confirmed."""


class WebhookRejected(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ProviderCheckout:
    provider_ref: str
    checkout_url: str


class SandboxProvider:
    name = "sandbox"

    def __init__(self, merchant: str, secret: str, frontend_url: str):
        self.merchant = merchant
        self._secret = secret
        self._frontend_url = frontend_url.rstrip("/")

    def create_checkout(
        self,
        *,
        public_ref: str,
        public_token: str,
        amount: str,
        currency: str,
        checkout_path: str = "/payment/sandbox",
        hold_minutes: Optional[int] = None,
    ) -> ProviderCheckout:
        # no network call: the reference and the signed return URL are the whole sandbox
        provider_ref = f"sandbox_{secrets.token_urlsafe(18)}"
        query = f"ref={quote(public_ref)}&token={quote(public_token)}"
        return ProviderCheckout(
            provider_ref=provider_ref,
            checkout_url=f"{self._frontend_url}{checkout_path}#{query}",
        )

    def refund(self, attempt, amount) -> str:
        # the sandbox moves no money; the ledger row is the proof of the refund
        return f"sandbox_rf_{secrets.token_urlsafe(18)}"

    def sign(self, raw: bytes) -> str:
        return hmac.new(self._secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()

    def build_event(
        self,
        *,
        event_id: str,
        event_type: str,
        payment_ref: str,
        amount: str,
        currency: str,
    ) -> tuple[bytes, str]:
        body = {
            "id": event_id,
            "type": event_type,
            "provider": self.name,
            "merchant": self.merchant,
            "payment_ref": payment_ref,
            "amount": amount,
            "currency": currency,
        }
        raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return raw, self.sign(raw)

    def parse_webhook(
        self, raw: bytes, signature: str | None, merchant_header: str | None
    ) -> dict:
        if merchant_header != self.merchant:
            raise WebhookRejected("merchant_mismatch")
        if not signature:
            raise WebhookRejected("signature_missing")
        expected = self.sign(raw)
        if not hmac.compare_digest(expected, signature.strip().lower()):
            raise WebhookRejected("signature_invalid")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise WebhookRejected("payload_invalid")
        if not isinstance(payload, dict):
            raise WebhookRejected("payload_invalid")
        if payload.get("provider") != self.name:
            raise WebhookRejected("provider_mismatch")
        if payload.get("merchant") != self.merchant:
            raise WebhookRejected("merchant_mismatch")
        for key in ("id", "type", "payment_ref", "amount", "currency"):
            value = payload.get(key)
            if not isinstance(value, str) or not value.strip():
                raise WebhookRejected("payload_invalid")
        return payload


# Stripe amounts are in the smallest unit; these currencies have none below the main one
ZERO_DECIMAL = {"BIF", "CLP", "DJF", "GNF", "JPY", "KMF", "KRW", "MGA", "PYG", "RWF", "UGX", "VND", "VUV",
                "XAF", "XOF", "XPF"}
# Checkout events that move a deposit; anything else from Stripe is acknowledged and dropped
STRIPE_EVENTS = {
    "checkout.session.completed": None,  # paid or pending, by payment_status
    "checkout.session.async_payment_succeeded": "payment.paid",
    "checkout.session.async_payment_failed": "payment.failed",
    "checkout.session.expired": "payment.failed",
}


def to_minor(amount: Decimal, currency: str) -> int:
    factor = 1 if currency.upper() in ZERO_DECIMAL else 100
    return int((Decimal(amount) * factor).to_integral_value())


def from_minor(value: int, currency: str) -> str:
    factor = 1 if currency.upper() in ZERO_DECIMAL else 100
    return format((Decimal(value) / factor).quantize(Decimal("0.01")), "f")


class StripeConnectProvider:
    """Stripe Checkout on the platform account; the salon's connected account is the seller and
    gets the whole deposit (destination charge, no platform fee). ``merchant`` is that account."""

    name = "stripe_connect"

    def __init__(self, account_id: Optional[str], frontend_url: str):
        self.merchant = account_id
        self._frontend_url = frontend_url.rstrip("/")

    @staticmethod
    def _client() -> None:
        stripe.api_key = settings.stripe_api_key

    def create_checkout(self, *, public_ref: str, public_token: str, amount: str, currency: str,
                        checkout_path: str = "/payment/sandbox", hold_minutes: Optional[int] = None) -> ProviderCheckout:
        self._client()
        # the page closes with the slot hold; Stripe allows 30 minutes to 24 hours
        minutes = min(max(int(hold_minutes or 30), 30), 24 * 60)
        back = f"{self._frontend_url}/payment/return#ref={quote(public_ref)}&token={quote(public_token)}"
        session = stripe.checkout.Session.create(
            mode="payment",
            line_items=[{"quantity": 1, "price_data": {
                "currency": currency.lower(), "unit_amount": to_minor(Decimal(amount), currency),
                "product_data": {"name": "Deposit"}}}],
            payment_intent_data={"transfer_data": {"destination": self.merchant}, "on_behalf_of": self.merchant,
                                 "metadata": {"public_ref": public_ref}},
            metadata={"public_ref": public_ref, "account": self.merchant},
            client_reference_id=public_ref,
            success_url=back,
            cancel_url=back,
            expires_at=int(time.time()) + minutes * 60,
            idempotency_key=f"xtrix-deposit-{public_ref}",
        )
        return ProviderCheckout(provider_ref=_field(session, "id"), checkout_url=_field(session, "url"))

    def refund(self, attempt, amount) -> str:
        self._client()
        session = stripe.checkout.Session.retrieve(attempt.provider_ref)
        intent = _field(session, "payment_intent")
        if not intent:
            raise PaymentProviderError("checkout has no payment to refund")
        refund = stripe.Refund.create(
            payment_intent=intent if isinstance(intent, str) else _field(intent, "id"),
            amount=to_minor(Decimal(amount), attempt.currency),
            # the money comes back from the salon's balance, where the deposit went
            reverse_transfer=True,
            metadata={"public_ref": attempt.public_ref},
            idempotency_key=f"xtrix-refund-{attempt.id}-{to_minor(Decimal(attempt.refunded_amount or 0), attempt.currency)}"
                            f"-{to_minor(Decimal(amount), attempt.currency)}",
        )
        return _field(refund, "id")

    def parse_webhook(self, raw: bytes, signature: str | None, merchant_header: str | None = None) -> dict | None:
        """The deposit event in the sandbox shape, or None for an event we don't use."""
        secret = settings.stripe_connect_webhook_secret
        if not secret:
            raise WebhookRejected("provider_unavailable")
        if not signature:
            raise WebhookRejected("signature_missing")
        try:
            event = stripe.Webhook.construct_event(raw, signature, secret)
        except stripe.SignatureVerificationError:
            raise WebhookRejected("signature_invalid")
        except ValueError:
            raise WebhookRejected("payload_invalid")
        event_type = _field(event, "type")
        if event_type not in STRIPE_EVENTS:
            return None
        obj = _field(_field(event, "data"), "object")
        mapped = STRIPE_EVENTS[event_type]
        if mapped is None:
            mapped = "payment.paid" if _field(obj, "payment_status") == "paid" else "payment.pending"
        currency = str(_field(obj, "currency") or "").upper()
        try:
            amount = from_minor(int(_field(obj, "amount_total")), currency)
        except (TypeError, ValueError, InvalidOperation):
            raise WebhookRejected("payload_invalid")
        metadata = _field(obj, "metadata") or {}
        return {"id": str(_field(event, "id")), "type": mapped, "payment_ref": str(_field(obj, "id")),
                "amount": amount, "currency": currency, "merchant": _field(metadata, "account")}


def _field(obj, key):
    if obj is None:
        return None
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def get_service_payment_provider(business_id: Optional[int] = None, db=None):
    """The provider that takes this salon's deposits, else None and deposits stay off.

    Stripe Connect when it is on and the salon's account can take charges; otherwise the
    non-production sandbox adapter, when that one is configured."""
    if settings.pilot_mode_enabled:
        return None
    from app.api.core import stripe_connect
    if stripe_connect.available():
        if business_id is None or db is None:
            return None
        row = stripe_connect.account_of(db, business_id)
        if row is None or not row.charges_enabled:
            return None
        return StripeConnectProvider(row.account_id, settings.frontend_url)
    if settings.service_payment_provider.strip().lower() != "sandbox":
        return None
    if settings.environment == "production":
        return None
    secret = settings.service_payment_webhook_secret
    if len(secret) < 16:
        return None
    return SandboxProvider(
        merchant=settings.service_payment_merchant,
        secret=secret,
        frontend_url=settings.frontend_url,
    )
