"""R19: an email when someone signs in from a device the account hasn't used, and a list of sessions."""
from fastapi.testclient import TestClient

from app.api.core.notification_templates import render_outbox_notification
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.refresh_token import RefreshToken
from app.main import app

client = TestClient(app)
PASSWORD = "Str0ng!Pass-word"
CHROME = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"


def _login(user, device, agent=CHROME):
    response = client.post(
        "/users/login",
        json={"email": user.email, "password": PASSWORD},
        headers={"X-Device-Id": device, "User-Agent": agent},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _mails(db, user):
    return db.query(NotificationOutbox).filter_by(user_id=user.id, kind="new_device_login").all()


def test_email_only_for_a_device_the_account_has_not_used(db, make_user):
    user = make_user("specialist", email="owner-r19@example.com", full_name="Jana")
    _login(user, "device-a")
    _login(user, "device-a")
    assert _mails(db, user) == []  # the first device and the same device again are not news

    _login(user, "device-b", IPHONE)
    mails = _mails(db, user)
    assert len(mails) == 1
    assert mails[0].recipient == "owner-r19@example.com"

    message = render_outbox_notification(db, mails[0])
    assert "iPhone" in message.text
    assert "/app/settings#settings-sessions" in message.text
    _login(user, "device-b", IPHONE)
    assert len(_mails(db, user)) == 1


def test_sessions_list_marks_this_device_and_survives_refresh(db, make_user):
    user = make_user("specialist", email="sessions-r19@example.com")
    first = _login(user, "device-a")
    _login(user, "device-b", IPHONE)
    refreshed = client.post(
        "/users/refresh", json={"refresh_token": first["refresh_token"]}, headers={"X-Device-Id": "device-a"},
    )
    assert refreshed.status_code == 200

    response = client.get(
        "/users/me/sessions",
        headers={"Authorization": f"Bearer {refreshed.json()['access_token']}", "X-Device-Id": "device-a"},
    )
    assert response.status_code == 200
    sessions = response.json()
    assert len(sessions) == 2  # the refreshed session is still one session
    current = [s for s in sessions if s["current"]]
    assert len(current) == 1 and "Chrome" in current[0]["device"]
    assert any("iPhone" in s["device"] for s in sessions)
    assert all("token" not in s for s in sessions)


def test_revoke_one_session(db, make_user):
    user = make_user("specialist", email="revoke-r19@example.com")
    other = make_user("specialist", email="other-r19@example.com")
    mine = _login(user, "device-a")
    phone = _login(user, "device-b", IPHONE)
    stranger = _login(other, "device-c")
    headers = {"Authorization": f"Bearer {mine['access_token']}", "X-Device-Id": "device-a"}

    phone_row = db.query(RefreshToken).filter_by(token=phone["refresh_token"]).one()
    stranger_row = db.query(RefreshToken).filter_by(token=stranger["refresh_token"]).one()
    assert client.delete(f"/users/me/sessions/{stranger_row.id}", headers=headers).status_code == 404

    assert client.delete(f"/users/me/sessions/{phone_row.id}", headers=headers).status_code == 204
    assert client.post("/users/refresh", json={"refresh_token": phone["refresh_token"]}).status_code == 401
    assert client.post("/users/refresh", json={"refresh_token": mine["refresh_token"]}).status_code == 200
    left = client.get("/users/me/sessions", headers=headers).json()
    assert len(left) == 1
