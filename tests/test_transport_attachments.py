"""D10: a file goes with the message by e-mail (SMTP, Gmail) and through the Xtrix Telegram bot."""
import smtplib

import requests
from pydantic import SecretStr

from app.api.core.config import settings
from app.api.core.notification_transport import (
    Attachment,
    CaptureNotificationTransport,
    OutboundMessage,
    SmtpConfig,
    SmtpEmailTransport,
    TelegramBotTransport,
)

FILE = Attachment("export.zip", "application/zip", b"PK\x03\x04zip-bytes")


class FakeSmtp:
    sent: list = []

    def __init__(self, host, port, timeout=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        FakeSmtp.sent.append(msg)
        return {}


def test_smtp_sends_the_file_as_an_attachment(monkeypatch):
    FakeSmtp.sent = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    transport = SmtpEmailTransport(SmtpConfig("smtp.example.net", 587, "", "", "noreply@xtrix.example"))
    result = transport.send(OutboundMessage("email", "owner@salon.cz", "Your export", subject="Export",
                                            attachments=(FILE,)))
    assert result.status == "sent"
    [msg] = FakeSmtp.sent
    [part] = list(msg.iter_attachments())
    assert part.get_filename() == "export.zip"
    assert part.get_content_type() == "application/zip"
    assert part.get_content() == FILE.content


class FakeResponse:
    status_code = 200

    def json(self):
        return {"ok": True, "result": {"message_id": 5}}


def test_telegram_sends_a_document_with_the_text_as_caption(monkeypatch):
    posts = []
    monkeypatch.setattr(requests, "post", lambda url, **kw: posts.append((url, kw)) or FakeResponse())
    monkeypatch.setattr(settings, "telegram_bot_token", SecretStr("123:abc"))
    result = TelegramBotTransport().send(OutboundMessage("telegram", "777001", "Your export",
                                                         attachments=(FILE,)))
    assert result.status == "sent" and result.provider_message_id == "5"
    [(url, kw)] = posts
    assert url.endswith("/sendDocument")
    assert kw["data"] == {"chat_id": 777001, "caption": "Your export"}
    assert kw["files"]["document"] == ("export.zip", FILE.content, "application/zip")


def test_telegram_without_a_file_still_sends_text(monkeypatch):
    posts = []
    monkeypatch.setattr(requests, "post", lambda url, **kw: posts.append((url, kw)) or FakeResponse())
    monkeypatch.setattr(settings, "telegram_bot_token", SecretStr("123:abc"))
    assert TelegramBotTransport().send(OutboundMessage("telegram", "777001", "Hi")).status == "sent"
    assert posts[0][0].endswith("/sendMessage")


def test_capture_keeps_the_file_names_only(monkeypatch):
    monkeypatch.setattr(settings, "capture_mail_file", "")
    transport = CaptureNotificationTransport()
    transport.send(OutboundMessage("email", "owner@salon.cz", "x", attachments=(FILE,)))
    assert transport.messages()[0].attachments == (FILE,)
