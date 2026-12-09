"""In production nothing goes to a contact that is known to be fake (decision 22.11).

Reserved domains (example.com and friends, .test, .invalid, .localhost, .example) and test phone
prefixes are dropped in the transport itself, for the platform sender and a salon's own keys
alike, so a seeded demo salon can't reach a real inbox even with live keys.
"""
import pytest
import requests
import smtplib

from app.api.core import notification_transport
from app.api.core.config import settings
from app.api.core.notification_transport import (
    OutboundMessage, SmtpConfig, SmtpEmailTransport, TwilioConfig, TwilioTransport,
)


class FakeSmtp:
    calls = []

    def __init__(self, host, port, timeout=None):
        FakeSmtp.calls.append(host)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        pass

    def login(self, *args):
        pass

    def send_message(self, msg):
        return {}


class FakeResponse:
    status_code = 201

    def json(self):
        return {"sid": "SM1"}


@pytest.fixture
def live(monkeypatch):
    FakeSmtp.calls = []
    posts = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(requests, "post", lambda url, **kw: posts.append(url) or FakeResponse())
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "pilot_mode_enabled", False)
    monkeypatch.setattr(settings, "email_provider", "smtp")
    monkeypatch.setattr(settings, "smtp_host", "smtp.xtrix.example")
    monkeypatch.setattr(settings, "smtp_from", "noreply@xtrix.cz")
    monkeypatch.setattr(settings, "twilio_sid", "AC1")
    monkeypatch.setattr(settings, "twilio_token", "t")
    monkeypatch.setattr(settings, "twilio_from", "+420600000000")
    return posts


def _email(to):
    return OutboundMessage(channel="email", recipient=to, subject="Hi", text="Hi")


def _sms(to):
    return OutboundMessage(channel="sms", recipient=to, text="Hi")


@pytest.mark.parametrize("to", ["anna@example.com", "Anna@EXAMPLE.ORG", "a@mail.example.net", "a@salon.test",
                                "a@x.invalid", "a@host.localhost", "a@demo.example"])
def test_reserved_domains_are_dropped_in_production(live, to):
    result = notification_transport.LiveNotificationTransport().send(_email(to))
    assert (result.status, result.error) == ("skipped", "test_contact")
    assert FakeSmtp.calls == []


def test_a_real_address_still_goes_out(live):
    assert notification_transport.LiveNotificationTransport().send(_email("anna@seznam.cz")).status == "sent"
    # a domain that only looks like one of them
    assert notification_transport.LiveNotificationTransport().send(_email("anna@myexample.com")).status == "sent"


def test_the_salon_keys_are_held_to_the_same_rule(live):
    salon_smtp = SmtpEmailTransport(SmtpConfig("smtp.linie.cz", 587, "u", "p", "hello@linie.cz"), name="salon_smtp")
    assert salon_smtp.send(_email("client@example.com")).error == "test_contact"
    salon_twilio = TwilioTransport(TwilioConfig("ACs", "t", "+420777000111", "whatsapp:+420777000111"))
    assert salon_twilio.send(_sms("+420700900001")).error == "test_contact"
    assert FakeSmtp.calls == [] and live == []


def test_test_phone_prefixes_are_dropped_and_more_come_from_settings(live, monkeypatch):
    transport = notification_transport.LiveNotificationTransport()
    # the demo seed's numbers and Twilio's magic test numbers
    assert transport.send(_sms("+420700900002")).error == "test_contact"
    assert transport.send(_sms("+15005550006")).error == "test_contact"
    monkeypatch.setattr(settings, "test_contact_phone_prefixes", "+420111")
    monkeypatch.setattr(settings, "test_contact_domains", "demo-salon.cz")
    assert transport.send(_sms("+420111222333")).error == "test_contact"
    assert transport.send(_email("a@demo-salon.cz")).error == "test_contact"
    assert transport.send(_sms("+420777999888")).status == "sent"
    assert len(live) == 1


def test_outside_production_test_contacts_still_reach_the_provider(live, monkeypatch):
    # staging and local checks send to test contacts on purpose, through fake or sandbox providers;
    # example.com and the like never get mail at all (no one can receive it there)
    monkeypatch.setattr(settings, "environment", "staging")
    monkeypatch.setattr(settings, "test_contact_domains", "demo-salon.cz")
    assert notification_transport.LiveNotificationTransport().send(_email("anna@demo-salon.cz")).status == "sent"
