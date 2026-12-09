"""EMAIL_ALLOWED_RECIPIENTS: staging sends real mail only to the test mailboxes, whatever the provider."""
import smtplib

import pytest
from pydantic import SecretStr

from app.api.core import notification_transport as nt
from app.api.core.config import settings
from app.api.core.notification_transport import LiveNotificationTransport, OutboundMessage


class FakeSmtp:
    sent: list = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        pass

    def login(self, *args):
        pass

    def send_message(self, msg):
        FakeSmtp.sent.append(msg["To"])
        return {}


@pytest.fixture
def live(monkeypatch):
    FakeSmtp.sent = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    for key, value in {"email_provider": "smtp", "smtp_host": "smtp.test", "smtp_from": "Xtrix <no-reply@xtrix.test>",
                       "smtp_user": "", "smtp_password": "", "pilot_mode_enabled": False}.items():
        monkeypatch.setattr(settings, key, value)
    return LiveNotificationTransport()


def mail(to):
    return OutboundMessage(channel="email", recipient=to, subject="Reset", text="Your link")


def test_no_allowlist_sends_to_everyone(live, monkeypatch):
    monkeypatch.setattr(settings, "email_allowed_recipients", "")
    assert live.send(mail("anyone@salon.cz")).status == "sent"
    assert FakeSmtp.sent == ["anyone@salon.cz"]


def test_allowlist_takes_exact_addresses_and_domains(live, monkeypatch):
    monkeypatch.setattr(settings, "email_allowed_recipients", " Tester@Mailbox.cz , @team.cz ")
    assert live.send(mail("tester@mailbox.cz")).status == "sent"
    assert live.send(mail("someone@team.cz")).status == "sent"
    for stranger in ("other@mailbox.cz", "client@salon.cz", "x@sub.team.cz", "team.cz@evil.cz"):
        result = live.send(mail(stranger))
        assert (result.status, result.error) == ("skipped", "email_recipient_not_allowed")
    assert FakeSmtp.sent == ["tester@mailbox.cz", "someone@team.cz"]


def test_allowlist_holds_for_gmail_too(live, monkeypatch):
    monkeypatch.setattr(settings, "email_allowed_recipients", "tester@mailbox.cz")
    monkeypatch.setattr(settings, "email_provider", "gmail")
    for key, value in {"gmail_from": "salon@mailbox.cz", "gmail_oauth_client_id": "id",
                       "gmail_oauth_client_secret": SecretStr("secret"), "gmail_refresh_token": SecretStr("token")}.items():
        monkeypatch.setattr(settings, key, value)
    called = []
    monkeypatch.setattr(live._gmail, "send", lambda message: called.append(message) or nt.DeliveryResult("sent", "gmail"))
    assert live.send(mail("client@salon.cz")).error == "email_recipient_not_allowed"
    assert called == []
    assert live.send(mail("tester@mailbox.cz")).status == "sent"


@pytest.mark.parametrize("address", ["load.client.1@example.com", "x@EXAMPLE.org", "a@example.net",
                                     "b@salon.test", "c@nowhere.invalid", "d@box.localhost", "e@mail.example.com"])
def test_reserved_domains_never_get_mail(live, monkeypatch, address):
    # seeded demo and load salons use them; with the live switch on, Brevo would get thousands of bounces
    monkeypatch.setattr(settings, "email_allowed_recipients", "")
    result = live.send(mail(address))
    assert (result.status, result.error) == ("skipped", "email_recipient_reserved_domain")
    assert FakeSmtp.sent == []


def test_lookalike_domains_still_get_mail(live, monkeypatch):
    monkeypatch.setattr(settings, "email_allowed_recipients", "")
    for address in ("a@example.cz", "b@myexample.com", "c@test.cz"):
        assert live.send(mail(address)).status == "sent"


def test_an_unconfigured_provider_still_says_so(live, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "email_allowed_recipients", "tester@mailbox.cz")
    assert live.send(mail("client@example.com")).error == "smtp_not_configured"
