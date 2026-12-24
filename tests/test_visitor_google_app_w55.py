"""W55: Google sign-in from the visitor app - no browser Origin, a native client id, the same login rules.

The app path is off until the Android or iOS client id is configured (empty by default). A token issued for the
web client id is not accepted on the app path, and an app token is not accepted on the web path.
"""
import pytest

from app.api.core.config import settings
from app.db.models.visitor_account import VisitorAccount, VisitorGoogleIdentity
from app.db.models.visitor_auth import VisitorChallenge, VisitorSession
from tests import test_visitor_google_credentials as google_fixtures

signed = google_fixtures.signed

APP = "/visitor/auth/google/app"
ANDROID = "visitor-android.apps.googleusercontent.com"
IOS = "visitor-ios.apps.googleusercontent.com"
WEB_ORIGIN = "https://visitor.example"


@pytest.fixture(autouse=True)
def app_ids(monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", WEB_ORIGIN)
    monkeypatch.setitem(vars(settings), "google_app_client_id_android", ANDROID)
    monkeypatch.setitem(vars(settings), "google_app_client_id_ios", IOS)


def private(response, status):
    assert response.status_code == status, response.text
    assert response.headers.get("cache-control") == "no-store"
    return response.json() if response.content else None


def nonce(client):
    data = private(client.post(APP + "/nonce", json={}), 200)
    assert data["nonce"].startswith("vch_") and data["expires_in"] == 300
    return data["nonce"]


def body(signed, raw, aud=ANDROID, **changes):
    return {"nonce": raw, "credential": signed.encode({"nonce": raw, "aud": aud, "azp": aud, **changes})}


def test_config_names_the_native_client_ids(client, monkeypatch):
    assert private(client.get(APP + "/config"), 200) == {
        "enabled": True, "android_client_id": ANDROID, "ios_client_id": IOS}
    monkeypatch.setitem(vars(settings), "google_app_client_id_ios", " ")
    assert private(client.get(APP + "/config"), 200) == {
        "enabled": True, "android_client_id": ANDROID, "ios_client_id": None}


def test_without_native_ids_the_app_path_is_off(client, db, signed, monkeypatch):
    monkeypatch.setitem(vars(settings), "google_app_client_id_android", "")
    monkeypatch.setitem(vars(settings), "google_app_client_id_ios", "")
    assert private(client.get(APP + "/config"), 200) == {
        "enabled": False, "android_client_id": None, "ios_client_id": None}
    private(client.post(APP + "/nonce", json={}), 503)
    assert db.query(VisitorChallenge).count() == 0


@pytest.mark.parametrize("aud", [ANDROID, IOS])
def test_an_app_token_signs_in_once(client, db, signed, aud):
    raw = nonce(client)
    request = body(signed, raw, aud)
    data = private(client.post(APP + "/login", json=request), 200)
    assert set(data) == {"session_token", "expires_at"}
    profile = private(client.get("/visitor/me", headers={"X-Visitor-Token": data["session_token"]}), 200)
    assert profile["google_connected"] is True and profile["email"] == "visitor+own@example.com"
    assert request["credential"] not in str(data)
    private(client.post(APP + "/login", json=request), 401)
    assert db.query(VisitorSession).count() == 1


def test_a_credential_manager_token_for_the_web_id_on_behalf_of_the_app_signs_in(client, db, signed):
    raw = nonce(client)
    request = {"nonce": raw, "credential": signed.encode({"nonce": raw, "aud": settings.google_client_id,
                                                           "azp": ANDROID})}
    assert set(private(client.post(APP + "/login", json=request), 200)) == {"session_token", "expires_at"}


def test_a_web_token_or_a_foreign_audience_is_refused(client, db, signed):
    for aud in [settings.google_client_id, "someone-else.apps.googleusercontent.com"]:
        raw = nonce(client)
        private(client.post(APP + "/login", json=body(signed, raw, aud)), 401)
    # the web id on behalf of a foreign app, or an app id on behalf of someone else
    for aud, azp in [(settings.google_client_id, "someone-else.apps.googleusercontent.com"), (ANDROID, IOS)]:
        raw = nonce(client)
        private(client.post(APP + "/login", json={"nonce": raw, "credential": signed.encode(
            {"nonce": raw, "aud": aud, "azp": azp})}), 401)
    assert db.query(VisitorSession).count() == db.query(VisitorAccount).count() == 0


def test_an_app_nonce_and_token_do_not_open_the_web_path(client, db, signed):
    raw = nonce(client)
    private(client.post("/visitor/auth/google/login", json=body(signed, raw), headers={"Origin": WEB_ORIGIN}), 401)
    web = private(client.post("/visitor/auth/google/nonce", json={}, headers={"Origin": WEB_ORIGIN}), 200)["nonce"]
    private(client.post(APP + "/login", json=body(signed, web)), 401)
    assert db.query(VisitorSession).count() == 0


def test_an_existing_email_still_needs_linking(client, db, signed):
    db.add(VisitorAccount(email_canonical="visitor+own@example.com", email_verified_at=signed.now,
                          hashed_password="existing-password-hash-canary"))
    db.commit()
    raw = nonce(client)
    private(client.post(APP + "/login", json=body(signed, raw)), 409)
    assert db.query(VisitorGoogleIdentity).count() == db.query(VisitorSession).count() == 0
