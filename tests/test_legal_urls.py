"""XT-1194/XT-1195: the sign-up pages link the texts they ask to accept, so /public/legal gives each published
version its page. A page without a published version is not offered (nothing to accept yet)."""
from app.api.core.config import settings


def test_a_published_version_comes_with_its_page(client, monkeypatch):
    monkeypatch.setattr(settings, "legal_visitor_terms_version", "2027-01-16")
    monkeypatch.setattr(settings, "legal_visitor_terms_url", " https://xtrix.test/visitor-terms ")
    monkeypatch.setattr(settings, "legal_terms_url", "https://xtrix.test/terms")
    body = client.get("/public/legal").json()
    assert body["visitor_terms"] == "2027-01-16"
    assert body["urls"] == {"terms": None, "dpa": None, "visitor_terms": "https://xtrix.test/visitor-terms"}


def test_nothing_published_means_no_pages(client):
    assert client.get("/public/legal").json()["urls"] == {"terms": None, "dpa": None, "visitor_terms": None}
