"""A request that can't get a database connection in time is told to retry, not shown a crash."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.api.core import error_handlers
from app.api.core.config import settings


@pytest.fixture
def tiny_pool():
    engine = create_engine(settings.database_url, pool_size=1, max_overflow=0, pool_timeout=1)
    yield engine
    engine.dispose()


@pytest.mark.parametrize("locale,expected", [
    ("en", "busy"), ("ru", "занят"), ("cz", "přetížen")])
def test_busy_pool_answers_503_with_retry_after(tiny_pool, locale, expected):
    app = FastAPI()
    app.add_exception_handler(Exception, error_handlers.general_exception_handler)
    app.add_exception_handler(SQLAlchemyError, error_handlers.database_exception_handler)

    @app.get("/needs-db")
    def needs_db():
        with tiny_pool.connect() as conn:
            return {"one": conn.execute(text("select 1")).scalar_one()}

    held = tiny_pool.connect()  # the only connection is taken by someone else
    try:
        response = TestClient(app, raise_server_exceptions=False).get("/needs-db", headers={"Accept-Language": locale})
    finally:
        held.close()
    assert response.status_code == 503, response.text
    assert response.headers.get("Retry-After") == "5"
    assert expected in response.json()["error"]["message"].lower()
