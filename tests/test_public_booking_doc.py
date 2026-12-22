"""The public booking contract says what really happens (W18, code audit "online booking").

The description used to say no confirmation is sent; the visit's confirmation has gone to the guest through the
outbox for a long time, and with a deposit only after the payment clears.
"""
import json
from pathlib import Path

CONTRACT = Path(__file__).resolve().parents[1] / "openapi.json"


def test_the_booking_endpoint_describes_the_confirmation_and_the_deposit():
    text = json.loads(CONTRACT.read_text())["paths"]["/public/booking/{slug}/bookings"]["post"]["description"]
    assert "No email confirmation" not in text
    assert "confirmation" in text and "deposit" in text
