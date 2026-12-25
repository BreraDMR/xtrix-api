"""Errors written as fixed English text reach the screen in the user's language (XT-1150).

Most errors go through i18n keys, but some endpoints raise HTTPException with a plain English
sentence or a bare key; a Czech or Russian salon saw them as they were. The error handler
translates them by Accept-Language; English stays word for word.
"""
import re
from pathlib import Path

from app.api.core.error_handlers import FIXED_DETAIL_KEYS, INTERNAL_DETAILS
from app.api.core.i18n import SUPPORTED_LOCALES, messages
from tests.tenant_world import build_tenant

DETAIL = re.compile(r'HTTPException\(\s*(?:status_code=)?\d+,\s*(?:detail=)?"([^"]+)"')


def _calendar(client, headers, ids, language):
    return client.get("/schedules/calendar", params={
        "specialist_id": ids, "date_from": "2027-03-10", "date_to": "2027-03-09",
    }, headers={**headers, "Accept-Language": language})


def test_a_fixed_english_error_comes_in_czech_and_russian(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070011")
    ids = [a["employee_user_id"]]
    english = _calendar(client, a["headers"], ids, "en")
    assert english.status_code == 422
    assert english.json()["error"]["message"] == "date_to cannot be earlier than date_from"
    czech = _calendar(client, a["headers"], ids, "cs-CZ").json()["error"]["message"]
    russian = _calendar(client, a["headers"], ids, "ru").json()["error"]["message"]
    assert czech == messages["date_range_reversed"]["cs"]
    assert russian == messages["date_range_reversed"]["ru"]
    assert "date_to" not in czech and "date_to" not in russian


def test_a_missing_record_and_a_refusal_come_in_czech(client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070011")
    b = build_tenant(client, make_user, headers_for, "Bravo", "+42070022")
    czech = {**a["headers"], "Accept-Language": "cs"}
    missing = client.put("/schedules/work/999999", json={"start_time": "09:00:00"}, headers=czech)
    assert missing.status_code == 404
    assert missing.json()["error"]["message"] == messages["not_found"]["cs"]
    # _("not_allowed") without a locale gave English; the handler gives the caller's language
    foreign = client.get("/schedules/calendar", params={
        "specialist_id": [b["employee_user_id"]], "date_from": "2027-03-10", "date_to": "2027-03-10",
    }, headers=czech)
    assert foreign.status_code == 403
    assert foreign.json()["error"]["message"] == messages["not_allowed"]["cs"]


def test_every_fixed_error_text_has_all_languages_or_is_internal():
    found = set()
    for path in Path("app").rglob("*.py"):
        found.update(DETAIL.findall(path.read_text(encoding="utf-8")))
    loose = sorted(text for text in found
                   if text not in FIXED_DETAIL_KEYS and text not in messages and text not in INTERNAL_DETAILS)
    assert loose == [], "add these to FIXED_DETAIL_KEYS (with i18n texts) or INTERNAL_DETAILS"
    for text, key in FIXED_DETAIL_KEYS.items():
        assert set(messages[key]) >= set(SUPPORTED_LOCALES), key
        assert messages[key]["en"].lower() == text.lower(), key
