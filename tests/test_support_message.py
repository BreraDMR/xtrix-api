"""XT-1208: «Write to us» in the CRM help panel. A short message (and a contact if the user wants) goes by e-mail to
the support address with the app version, the screen and the language. No support address configured - the form is
off (config says so, the message is refused); the e-mail goes only through the installation's own transport."""
from app.api.core.config import settings
from app.api.core.notification_transport import DeliveryResult
from app.api.v1.endpoints import support


class FakeTransport:
    def __init__(self, status="sent"):
        self.status = status
        self.sent = []

    def send(self, message):
        self.sent.append(message)
        return DeliveryResult(self.status, "fake")


def _transport(monkeypatch, status="sent"):
    fake = FakeTransport(status)
    monkeypatch.setattr(support, "get_notification_transport", lambda: fake)
    return fake


def test_without_a_support_address_the_form_is_off(client, make_user, headers_for, monkeypatch):
    monkeypatch.setattr(settings, "support_email", "")
    fake = _transport(monkeypatch)
    headers = headers_for(make_user("business_owner"))
    assert client.get("/support/config", headers=headers).json() == {"enabled": False}
    answer = client.post("/support/messages", headers=headers, json={"message": "Hello"})
    assert answer.status_code == 404
    assert answer.json()["error"]["detail"]["code"] == "support_unavailable"
    assert fake.sent == []


def test_the_message_goes_to_support_with_the_context(client, make_user, headers_for, monkeypatch):
    monkeypatch.setattr(settings, "support_email", " help@xtrix.test ")
    fake = _transport(monkeypatch)
    user = make_user("business_owner")
    headers = headers_for(user)
    assert client.get("/support/config", headers=headers).json() == {"enabled": True}
    answer = client.post("/support/messages", headers=headers, json={
        "message": "  The calendar does not scroll  ", "contact": "+420 777 000 111",
        "screen": "/app/calendar", "app_version": "1.4.2", "language": "cs"})
    assert answer.status_code == 202
    assert answer.json() == {"status": "sent"}
    [mail] = fake.sent
    assert mail.channel == "email" and mail.recipient == "help@xtrix.test"
    assert str(user.id) in mail.subject
    for part in ("The calendar does not scroll", "+420 777 000 111", "/app/calendar", "1.4.2", "cs",
                 f"user {user.id}", "business_owner"):
        assert part in mail.text


def test_an_empty_or_huge_message_is_refused(client, make_user, headers_for, monkeypatch):
    monkeypatch.setattr(settings, "support_email", "help@xtrix.test")
    fake = _transport(monkeypatch)
    headers = headers_for(make_user("business_owner"))
    assert client.post("/support/messages", headers=headers, json={"message": "   "}).status_code == 422
    assert client.post("/support/messages", headers=headers, json={"message": "x" * 4001}).status_code == 422
    assert fake.sent == []


def test_a_transport_that_did_not_take_it_is_an_error(client, make_user, headers_for, monkeypatch):
    monkeypatch.setattr(settings, "support_email", "help@xtrix.test")
    _transport(monkeypatch, "failed")
    headers = headers_for(make_user("business_owner"))
    answer = client.post("/support/messages", headers=headers, json={"message": "Hello"})
    assert answer.status_code == 503
    assert answer.json()["error"]["detail"]["code"] == "support_send_failed"


def test_only_signed_in_staff(client, monkeypatch):
    monkeypatch.setattr(settings, "support_email", "help@xtrix.test")
    assert client.post("/support/messages", json={"message": "Hello"}).status_code == 401
