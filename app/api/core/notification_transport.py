"""Transport boundary for messages sent to a business's clients.

Every live provider returns what actually happened: sent, skipped or failed. The capture
transport stores messages in memory and reports ``captured``, which is not a delivery - it is
only selected explicitly through NOTIFICATION_TRANSPORT=capture, so a missing provider in
production can never look like a successful send.
"""
import json
import logging
import smtplib
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Literal, Protocol, runtime_checkable

import requests

from app.api.core.config import settings
from app.api.core.logger import mask_email, mask_phone
from app.api.core.sms_text import is_gsm7, plain_latin, sms_parts

logger = logging.getLogger(__name__)

Channel = Literal["email", "sms", "whatsapp", "push", "telegram", "instagram", "tg_business"]
EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"
TELEGRAM_API_URL = "https://api.telegram.org"
# C12: Instagram API with Instagram Login (graph.instagram.com), one pinned version
INSTAGRAM_API_URL = "https://graph.instagram.com/v21.0"
BULKGATE_URL = "https://portal.bulkgate.com/api/1.0/simple/transactional"
Status = Literal["sent", "captured", "skipped", "failed"]


# RFC 2606 / 6761: these never belong to a real person
RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_TLDS = ("example", "test", "invalid", "localhost")
# the demo seed's numbers and Twilio's magic test numbers
TEST_PHONE_PREFIXES = ("+420700900", "+1500555")


def _listed(raw: str) -> list[str]:
    return [item.strip().casefold() for item in raw.split(",") if item.strip()]


def is_test_contact(channel: str, recipient: str) -> bool:
    """A contact known to be fake: in production nothing is sent to it (decision 22.11)."""
    value = recipient.strip().casefold()
    if channel == "email":
        domain = value.rpartition("@")[2]
        domains = (*RESERVED_DOMAINS, *_listed(settings.test_contact_domains))
        return (domain.rpartition(".")[2] in RESERVED_TLDS
                or any(domain == d or domain.endswith("." + d) for d in domains))
    if channel in ("sms", "whatsapp"):
        phone = value.removeprefix("whatsapp:")
        return phone.startswith((*TEST_PHONE_PREFIXES, *_listed(settings.test_contact_phone_prefixes)))
    return False


def blocked_test_contact(message: "OutboundMessage", provider: str) -> "DeliveryResult | None":
    if settings.environment == "production" and is_test_contact(message.channel, message.recipient):
        return DeliveryResult("skipped", provider, error="test_contact")
    return None


@dataclass(frozen=True)
class Attachment:
    """A file sent with the message (D10): by e-mail as an attachment, by Telegram as a document."""
    filename: str
    content_type: str
    content: bytes


TELEGRAM_CAPTION_LIMIT = 1024


@dataclass(frozen=True)
class OutboundMessage:
    channel: Channel
    recipient: str
    text: str
    subject: str = ""
    html: str | None = None
    # extra fields for the app on the phone (push), inline buttons {"buttons": [[{text, data}]]} (telegram)
    data: dict | None = None
    # email only: pictures the HTML shows as <img src="cid:...">, as (cid, PNG bytes) (R21 QR payment)
    images: tuple[tuple[str, bytes], ...] = ()
    # e-mail and Telegram only; the other channels ignore them
    attachments: tuple[Attachment, ...] = ()


def attach_images(mime: EmailMessage, message: OutboundMessage) -> None:
    """Put the message's pictures next to its HTML part (multipart/related), so mail apps show them inline."""
    if not message.images or not message.html:
        return
    html_part = mime.get_payload()[-1]
    for cid, png in message.images:
        html_part.add_related(png, maintype="image", subtype="png", cid=f"<{cid}>")


@dataclass(frozen=True)
class DeliveryResult:
    status: Status
    provider: str
    provider_message_id: str | None = None
    error: str | None = None

    @property
    def delivered(self) -> bool:
        # a captured message never reached the client, even though the transport accepted it
        return self.status == "sent"


@dataclass(frozen=True)
class ChannelCapabilities:
    """What a channel allows, so the channel order (C4) and the templates (C3) don't guess."""
    # may we write first, or must the client have written to us
    can_start_conversation: bool
    # after the client's last message, how long free text is allowed; None - no window
    reply_window_hours: int | None
    # free text outside the window needs a template approved by the provider
    needs_template: bool
    # characters in one message; None - no practical limit
    max_length: int | None


CHANNEL_CAPABILITIES: dict[str, ChannelCapabilities] = {
    "email": ChannelCapabilities(True, None, False, None),
    # Twilio splits and joins up to 10 segments
    "sms": ChannelCapabilities(True, None, False, 1600),
    "whatsapp": ChannelCapabilities(True, 24, True, 4096),
    # a bot can only write to someone who has opened it
    "telegram": ChannelCapabilities(False, None, False, 4096),
    # C12: only an answer, and only within a day of the client's last message; 1000 characters per message
    "instagram": ChannelCapabilities(False, 24, False, 1000),
    # C11: the salon's bot answering for the owner's own account (Telegram Business), chats active in the last day
    "tg_business": ChannelCapabilities(False, 24, False, 4096),
    "push": ChannelCapabilities(True, None, False, 178),
}


@runtime_checkable
class NotificationTransport(Protocol):
    name: str

    def send(self, message: OutboundMessage) -> DeliveryResult: ...


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    user: str
    password: str
    # the From header, with or without a display name
    sender: str


def add_attachments(msg: EmailMessage, attachments: tuple[Attachment, ...]) -> None:
    for item in attachments:
        maintype, _, subtype = item.content_type.partition("/")
        msg.add_attachment(item.content, maintype=maintype or "application",
                           subtype=subtype or "octet-stream", filename=item.filename)


class SmtpEmailTransport:
    """The platform SMTP from settings, or a salon's own server when a config is given."""

    name = "smtp"

    def __init__(self, config: SmtpConfig | None = None, name: str | None = None) -> None:
        self._config = config
        if name:
            self.name = name

    def _current(self) -> SmtpConfig:
        # settings are read per send, so a changed environment needs no restart
        return self._config or SmtpConfig(settings.smtp_host, settings.smtp_port, settings.smtp_user,
                                          settings.smtp_password, settings.smtp_from)

    def send(self, message: OutboundMessage) -> DeliveryResult:
        if message.channel != "email":
            return DeliveryResult("skipped", self.name, error="unsupported_channel")
        blocked = blocked_test_contact(message, self.name)
        if blocked:
            return blocked
        config = self._current()
        if not config.host or not config.sender:
            logger.warning("SMTP not configured, skip email to %s", mask_email(message.recipient))
            return DeliveryResult("skipped", self.name, error="smtp_not_configured")
        msg = EmailMessage()
        msg["Subject"] = message.subject
        msg["From"] = config.sender
        msg["To"] = message.recipient
        msg.set_content(message.text)
        if message.html:
            msg.add_alternative(message.html, subtype="html")
            attach_images(msg, message)
        add_attachments(msg, message.attachments)
        try:
            with smtplib.SMTP(config.host, config.port, timeout=15) as server:
                server.starttls()
                if config.user and config.password:
                    server.login(config.user, config.password)
                refused = server.send_message(msg)
            if refused:
                logger.error(
                    "SMTP refused %s recipient(s) for %s", len(refused), mask_email(message.recipient)
                )
                return DeliveryResult("failed", self.name, error="smtp_recipient_refused")
            return DeliveryResult("sent", self.name)
        except Exception as exc:
            # the exception text may quote the server's answer; the type is enough to act on
            logger.error("Email send failed via %s for %s: %s", self.name, mask_email(message.recipient),
                         type(exc).__name__)
            return DeliveryResult("failed", self.name, error=f"smtp_error:{type(exc).__name__}")


@dataclass(frozen=True)
class TwilioConfig:
    sid: str
    token: str
    sms_from: str
    # whatsapp:+420...
    whatsapp_from: str
    # C6: where Twilio posts delivery statuses for a salon's own account; empty - none asked
    status_callback: str = ""
    # C6: a salon's approved WhatsApp templates {kind: {content_sid, variables}}; None - the platform's account,
    # which keeps sending text as before
    whatsapp_templates: dict | None = None


class TwilioTransport:
    """The platform Twilio account from settings, or a salon's own when a config is given."""

    name = "twilio"

    def __init__(self, config: TwilioConfig | None = None, name: str | None = None) -> None:
        self._config = config
        if name:
            self.name = name

    def _current(self) -> TwilioConfig:
        return self._config or TwilioConfig(settings.twilio_sid, settings.twilio_token, settings.twilio_from,
                                            settings.twilio_whatsapp_from)

    def send(self, message: OutboundMessage) -> DeliveryResult:
        if message.channel not in ("sms", "whatsapp"):
            return DeliveryResult("skipped", self.name, error="unsupported_channel")
        blocked = blocked_test_contact(message, self.name)
        if blocked:
            return blocked
        config = self._current()
        sender = config.whatsapp_from if message.channel == "whatsapp" else config.sms_from
        if not config.sid or not config.token or not sender:
            logger.warning(
                "Twilio %s not configured, skip message to %s",
                message.channel,
                mask_phone(message.recipient),
            )
            return DeliveryResult("skipped", self.name, error="twilio_not_configured")
        to = message.recipient
        if message.channel == "whatsapp":
            if not to.startswith("whatsapp:"):
                if not to.startswith("+"):
                    to = f"+{to}"
                to = f"whatsapp:{to}"
        content = {"Body": sms_body(message.text) if message.channel == "sms" else message.text}
        whatsapp = (message.data or {}).get("whatsapp") if message.channel == "whatsapp" else None
        if whatsapp and config.whatsapp_templates is not None and not whatsapp.get("window_open"):
            # outside WhatsApp's 24-hour window only an approved template goes (C6)
            template = config.whatsapp_templates.get(whatsapp.get("kind"))
            if not template:
                return DeliveryResult("skipped", self.name, error="whatsapp_template_missing")
            values = whatsapp.get("values") or {}
            content = {"ContentSid": template["content_sid"], "ContentVariables": json.dumps(
                {str(index): str(values.get(name) or "") for index, name in enumerate(template["variables"], 1)},
                ensure_ascii=False)}
        url = f"https://api.twilio.com/2010-04-01/Accounts/{config.sid}/Messages.json"
        try:
            resp = requests.post(
                url,
                data={"From": sender, "To": to, **content,
                      **({"StatusCallback": config.status_callback} if config.status_callback else {})},
                auth=(config.sid, config.token),
                timeout=10,
            )
            if 200 <= resp.status_code < 300:
                try:
                    provider_id = resp.json().get("sid")
                except ValueError:
                    provider_id = None
                return DeliveryResult("sent", self.name, provider_message_id=provider_id)
            logger.error("Twilio %s send failed: %s %s", message.channel, resp.status_code, resp.text)
            return DeliveryResult("failed", self.name, error=f"twilio_http:{resp.status_code}")
        except Exception as exc:
            logger.error(
                "Twilio %s send exception for %s: %s", message.channel, mask_phone(to), exc
            )
            return DeliveryResult("failed", self.name, error=f"twilio_error:{type(exc).__name__}")


def sms_body(text: str) -> str:
    """The SMS text as sent: in plain Latin unless SMS_PLAIN_LATIN is off (W67)."""
    return plain_latin(text) if settings.sms_plain_latin else text


def sms_unicode(body: str) -> bool:
    """Whether BulkGate gets this body as Unicode; 7-bit is cheaper, anything left outside it (Cyrillic) needs it."""
    return not (is_gsm7(body) if settings.sms_plain_latin else body.isascii())


def billed_parts(text: str) -> int:
    """How many parts this text costs the way we send it."""
    body = sms_body(text)
    return sms_parts(body, unicode=sms_unicode(body))[1]


@dataclass(frozen=True)
class BulkGateConfig:
    application_id: str
    application_token: str
    # a registered name (gText), an own verified number (gOwn), or empty - BulkGate's system number (gSystem)
    sender: str


class BulkGateTransport:
    """Transactional SMS through a BulkGate application: a salon's own (decision 22.11) or the platform's."""

    name = "bulkgate"

    def __init__(self, config: BulkGateConfig, name: str | None = None) -> None:
        self._config = config
        if name:
            self.name = name

    def send(self, message: OutboundMessage) -> DeliveryResult:
        if message.channel != "sms":
            return DeliveryResult("skipped", self.name, error="unsupported_channel")
        blocked = blocked_test_contact(message, self.name)
        if blocked:
            return blocked
        sender = self._config.sender
        if not sender:
            sent_as = {"sender_id": "gSystem"}
        elif sender.startswith("+"):
            sent_as = {"sender_id": "gOwn", "sender_id_value": sender.lstrip("+")}
        else:
            sent_as = {"sender_id": "gText", "sender_id_value": sender}
        text = sms_body(message.text)
        body = {
            "application_id": self._config.application_id,
            "application_token": self._config.application_token,
            "number": message.recipient.lstrip("+"),
            "text": text,
            "unicode": sms_unicode(text),
            **sent_as,
        }
        try:
            resp = requests.post(BULKGATE_URL, json=body, timeout=10)
        except Exception as exc:
            # the token travels in the body; the exception text is never logged
            logger.error("BulkGate send exception: %s", type(exc).__name__)
            return DeliveryResult("failed", self.name, error=f"bulkgate_error:{type(exc).__name__}")
        try:
            answer = resp.json()
        except ValueError:
            answer = {}
        data = answer.get("data") if isinstance(answer, dict) else None
        if 200 <= resp.status_code < 300 and isinstance(data, dict) and data.get("status") == "accepted":
            return DeliveryResult("sent", self.name, provider_message_id=str(data.get("sms_id") or "") or None)
        kind = answer.get("type") if isinstance(answer, dict) else None
        if isinstance(kind, str) and kind:
            logger.error("BulkGate refused an SMS to %s: %s", mask_phone(message.recipient), kind)
            # a number BulkGate calls invalid never gets right by retrying
            status = "skipped" if kind == "invalid_phone_number" else "failed"
            return DeliveryResult(status, self.name, error=f"bulkgate:{kind}"[:100])
        logger.error("BulkGate send failed: %s", resp.status_code)
        return DeliveryResult("failed", self.name, error=f"bulkgate_http:{resp.status_code}")


class ExpoPushTransport:
    """One message per call: a ticket tells whether Expo took it, not whether the phone showed it."""

    name = "expo"

    def send(self, message: OutboundMessage) -> DeliveryResult:
        if message.channel != "push":
            return DeliveryResult("skipped", self.name, error="unsupported_channel")
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        access_token = settings.expo_push_access_token.get_secret_value()
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        body = {"to": message.recipient, "title": message.subject, "body": message.text, "sound": "default"}
        if message.data:
            body["data"] = message.data
        try:
            resp = requests.post(EXPO_PUSH_URL, json=[body], headers=headers, timeout=10)
        except Exception as exc:
            logger.error("Expo push send exception: %s", exc)
            return DeliveryResult("failed", self.name, error=f"expo_error:{type(exc).__name__}")
        if not 200 <= resp.status_code < 300:
            logger.error("Expo push send failed: %s %s", resp.status_code, resp.text[:300])
            return DeliveryResult("failed", self.name, error=f"expo_http:{resp.status_code}")
        try:
            ticket = (resp.json().get("data") or [{}])[0]
        except (ValueError, AttributeError, IndexError):
            return DeliveryResult("failed", self.name, error="expo_bad_response")
        if ticket.get("status") == "ok":
            return DeliveryResult("sent", self.name, provider_message_id=ticket.get("id"))
        code = str((ticket.get("details") or {}).get("error") or "unknown")
        if code == "DeviceNotRegistered":
            # the app was removed from the phone; retrying would never work
            return DeliveryResult("skipped", self.name, error="push_device_not_registered")
        logger.error("Expo push ticket error: %s", code)
        return DeliveryResult("failed", self.name, error=f"expo:{code}"[:500])


class TelegramBotTransport:
    """The Xtrix service bot (plain text to a linked staff chat), or a salon's own bot with its token."""

    name = "telegram"

    def __init__(self, token: str | None = None, name: str | None = None,
                 business_connection_id: str | None = None) -> None:
        self._token = token
        # C11: with a connection the bot writes as the owner's own account (Telegram Business)
        self._business = business_connection_id
        if name:
            self.name = name

    def send(self, message: OutboundMessage) -> DeliveryResult:
        if message.channel != ("tg_business" if self._business else "telegram"):
            return DeliveryResult("skipped", self.name, error="unsupported_channel")
        token = self._token or settings.telegram_bot_token.get_secret_value()
        if not token:
            return DeliveryResult("skipped", self.name, error="telegram_not_configured")
        try:
            chat_id = int(message.recipient)
        except ValueError:
            return DeliveryResult("skipped", self.name, error="telegram_bad_chat")
        try:
            # the token is part of the URL: never log the URL or the exception text
            if message.attachments:
                # one document per message is all D10 needs; the text goes along as its caption
                item = message.attachments[0]
                resp = requests.post(
                    f"{TELEGRAM_API_URL}/bot{token}/sendDocument",
                    data={"chat_id": chat_id, "caption": message.text[:TELEGRAM_CAPTION_LIMIT]},
                    files={"document": (item.filename, item.content, item.content_type)}, timeout=60)
                return self._result(resp)
            outgoing: dict = {"chat_id": chat_id, "text": message.text}
            if self._business:
                outgoing["business_connection_id"] = self._business
            buttons = (message.data or {}).get("buttons")
            if buttons:
                # a button either opens a link or comes back to the bot as a press
                outgoing["reply_markup"] = {"inline_keyboard": [
                    [{"text": button["text"], **({"url": button["url"]} if "url" in button
                                                 else {"callback_data": button["data"]})} for button in line]
                    for line in buttons]}
            resp = requests.post(f"{TELEGRAM_API_URL}/bot{token}/sendMessage", json=outgoing, timeout=10)
        except Exception as exc:
            logger.error("Telegram send exception: %s", type(exc).__name__)
            return DeliveryResult("failed", self.name, error=f"telegram_error:{type(exc).__name__}")
        return self._result(resp)

    def _result(self, resp) -> DeliveryResult:
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if 200 <= resp.status_code < 300 and body.get("ok"):
            return DeliveryResult("sent", self.name,
                                  provider_message_id=str((body.get("result") or {}).get("message_id") or "") or None)
        if resp.status_code == 403:
            # the person blocked the bot or deleted the chat; retrying would never work
            return DeliveryResult("skipped", self.name, error="telegram_blocked")
        logger.error("Telegram send failed: %s", resp.status_code)
        return DeliveryResult("failed", self.name, error=f"telegram_http:{resp.status_code}")


class InstagramTransport:
    """A salon's own Instagram account (C12): a text answer in Direct through its Meta app's token.

    The 24-hour window is checked by the inbox before this is called; Meta refuses outside it anyway.
    """

    name = "salon_instagram"

    def __init__(self, account_id: str, token: str) -> None:
        self._account_id, self._token = account_id, token

    def send(self, message: OutboundMessage) -> DeliveryResult:
        if message.channel != "instagram":
            return DeliveryResult("skipped", self.name, error="unsupported_channel")
        if not message.recipient.isdigit():
            return DeliveryResult("skipped", self.name, error="instagram_bad_recipient")
        try:
            resp = requests.post(f"{INSTAGRAM_API_URL}/{self._account_id}/messages",
                                 json={"recipient": {"id": message.recipient}, "message": {"text": message.text[:1000]}},
                                 headers={"Authorization": f"Bearer {self._token}"}, timeout=10)
        except Exception as exc:
            # the token is in the headers: never log the request or the exception text
            logger.error("Instagram send exception: %s", type(exc).__name__)
            return DeliveryResult("failed", self.name, error=f"instagram_error:{type(exc).__name__}")
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if 200 <= resp.status_code < 300 and body.get("message_id"):
            return DeliveryResult("sent", self.name, provider_message_id=str(body["message_id"]))
        code = ((body.get("error") or {}) if isinstance(body, dict) else {}).get("code")
        logger.error("Instagram send failed: %s %s", resp.status_code, code)
        return DeliveryResult("failed", self.name, error=f"instagram_http:{resp.status_code}:{code or ''}".rstrip(":"))


# RFC 2606 / 6761: nobody can receive mail there. Demo and load seeds use them, so with live delivery
# on they would only bounce and hurt the sender's standing at the provider.
RESERVED_MAIL_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_MAIL_TLDS = ("test", "invalid", "localhost", "example")


def is_reserved_domain(address: str) -> bool:
    domain = address.strip().rpartition("@")[2].casefold().rstrip(".")
    return (domain.rpartition(".")[2] in RESERVED_MAIL_TLDS
            or any(domain == base or domain.endswith("." + base) for base in RESERVED_MAIL_DOMAINS))


class LiveNotificationTransport:
    name = "live"

    def __init__(self) -> None:
        self._smtp = SmtpEmailTransport()
        from app.api.core.gmail_transport import GmailEmailTransport
        self._gmail = GmailEmailTransport()
        self._twilio = TwilioTransport()
        self._expo = ExpoPushTransport()
        self._telegram = TelegramBotTransport()

    def send(self, message: OutboundMessage) -> DeliveryResult:
        if not settings.channel_open(message.channel):
            return DeliveryResult("skipped", self.name, error="pilot_delivery_disabled")
        # in front of every provider, Gmail included
        blocked = blocked_test_contact(message, self.name)
        if blocked:
            return blocked
        if message.channel == "email":
            # with no provider set up, the provider itself says so (smtp_not_configured is the useful hint)
            if settings.email_provider_configured and is_reserved_domain(message.recipient):
                return DeliveryResult("skipped", self.name, error="email_recipient_reserved_domain")
            if settings.email_provider_configured and not settings.email_recipient_allowed(message.recipient):
                logger.info("Email to %s skipped: not in EMAIL_ALLOWED_RECIPIENTS", mask_email(message.recipient))
                return DeliveryResult("skipped", self.name, error="email_recipient_not_allowed")
            return (self._gmail if settings.email_provider == "gmail" else self._smtp).send(message)
        if message.channel in ("sms", "whatsapp"):
            return self._twilio.send(message)
        if message.channel == "push":
            return self._expo.send(message)
        if message.channel == "telegram":
            return self._telegram.send(message)
        return DeliveryResult("skipped", self.name, error="unsupported_channel")


class CaptureNotificationTransport:
    """In-memory transport for local checks; it never opens a network connection."""

    name = "capture"

    def __init__(self) -> None:
        self._messages: list[OutboundMessage] = []
        self._lock = threading.Lock()

    def send(self, message: OutboundMessage) -> DeliveryResult:
        with self._lock:
            self._messages.append(message)
            self._write_file(message)
        if message.channel == "email":
            masked = mask_email(message.recipient)
        elif message.channel == "push":
            masked = f"{message.recipient[:18]}***"
        else:
            masked = mask_phone(message.recipient)
        logger.info(
            "Notification captured by capture transport for %s (%s); nothing was sent",
            masked,
            message.channel,
        )
        return DeliveryResult("captured", self.name)

    def _write_file(self, message: OutboundMessage) -> None:
        path = (settings.capture_mail_file or "").strip()
        if not path:
            return
        record = {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "channel": message.channel,
            "recipient": message.recipient,
            "subject": message.subject,
            "text": message.text,
            "html": message.html,
            "data": message.data,
            "images": [cid for cid, _png in message.images],
            "attachments": [{"filename": a.filename, "size": len(a.content)} for a in message.attachments],
        }
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def messages(self) -> list[OutboundMessage]:
        with self._lock:
            return list(self._messages)

    def clear(self) -> None:
        with self._lock:
            self._messages.clear()


_transport: NotificationTransport | None = None
_transport_lock = threading.Lock()


def _build_transport() -> NotificationTransport:
    mode = (settings.notification_transport or "").strip().lower()
    if mode == "capture":
        logger.warning(
            "Notification transport is set to capture: messages are kept in memory and are NOT delivered"
        )
        return CaptureNotificationTransport()
    if mode not in ("", "live"):
        logger.warning("Unknown notification transport %r, falling back to live providers", mode)
    return LiveNotificationTransport()


class DisabledNotificationTransport:
    name = "disabled"

    def send(self, message: OutboundMessage) -> DeliveryResult:
        return DeliveryResult("skipped", self.name, error="pilot_delivery_disabled")


def get_notification_transport() -> NotificationTransport:
    if not settings.channel_open("email") and not settings.channel_open("sms"):
        return DisabledNotificationTransport()
    global _transport
    if _transport is None:
        with _transport_lock:
            if _transport is None:
                _transport = _build_transport()
    return _transport
