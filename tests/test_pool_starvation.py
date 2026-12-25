"""API-POOL-01 (XT-651): parallel requests must not starve the connection pool.

A request that holds its session's connection and asks the pool for a second one (schema inspection through the
engine) waits for the others doing the same: under a burst nobody gets the second connection and everyone answers
503 after the pool timeout. A small pool makes it show with a handful of requests."""
import asyncio

import httpx
from sqlalchemy import create_engine

from app.api.core.config import settings
from app.db import session as db_session


def test_a_burst_of_requests_is_answered_with_a_small_pool(client, make_user, headers_for, monkeypatch):
    from app.main import app
    headers = headers_for(make_user("business_owner"))
    assert client.post("/businesses/", json={"name": "Pool Salon", "business_type": "salon"},
                       headers=headers).status_code == 200
    small = create_engine(settings.database_url, pool_size=2, max_overflow=0, pool_timeout=3)
    monkeypatch.setattr(settings, "db_pool_size", 2)
    monkeypatch.setattr(settings, "db_max_overflow", 0)
    db_session.SessionLocal.configure(bind=small)
    try:
        async def burst():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pool") as http:
                return await asyncio.gather(*[http.get("/clients/", headers=headers) for _ in range(24)])
        codes = [response.status_code for response in asyncio.run(burst())]
    finally:
        db_session.SessionLocal.configure(bind=db_session.engine)
        small.dispose()
    assert codes == [200] * 24
