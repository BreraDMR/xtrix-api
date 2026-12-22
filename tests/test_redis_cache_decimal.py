"""I3: money now reads as Decimal; the Redis cache must still store it instead of silently skipping the entry."""
import json
from decimal import Decimal

from app.api.core import redis_client


class _Store:
    def __init__(self):
        self.data = {}

    def setex(self, key, ttl, value):
        self.data[key] = value

    def get(self, key):
        return self.data.get(key)


def test_analytics_with_decimal_money_is_cached(monkeypatch):
    store = _Store()
    monkeypatch.setattr(redis_client, "_redis", store)
    monkeypatch.setattr(redis_client, "REDIS_AVAILABLE", True)

    redis_client.cache_analytics("visits_statistics", {"total_revenue": Decimal("1234.50"), "visits": 3},
                                 business_id=7)

    cached = redis_client.get_cached_analytics("visits_statistics", business_id=7)
    assert cached == {"total_revenue": 1234.5, "visits": 3}


def test_client_and_visit_with_decimal_money_are_cached(monkeypatch):
    store = _Store()
    monkeypatch.setattr(redis_client, "_redis", store)
    monkeypatch.setattr(redis_client, "REDIS_AVAILABLE", True)

    redis_client.cache_client(5, {"id": 5, "loyalty_cashback": Decimal("10.10")})
    redis_client.cache_visit(9, {"id": 9, "price": Decimal("0.1")})

    assert redis_client.get_cached_client(5) == {"id": 5, "loyalty_cashback": 10.1}
    assert json.loads(store.data[redis_client.get_visit_cache_key(9)])["price"] == 0.1
