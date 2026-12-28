"""Localized email texts for booking lifecycle notifications.

The outbox stores template variables, not a rendered message: the link is issued when the
message is about to be sent and the raw token only lives in the email, never in the database.
HTML is built by escaping the whole text, so client names and service names cannot inject tags.
"""
from datetime import datetime, timezone
import re
from html import escape
from typing import Optional
from urllib.parse import quote

from sqlalchemy.orm import Session

from app.api.core import booking_manage_access
from app.api.core import campaign_service, channel_accounts, notification_push, telegram_bot, telegram_join
from app.api.core import login_devices, questionnaire_reminder, sms_balance, sms_templates, spd_payment, subscription_cancel_mail
from app.api.core import subscription_prices, visit_reviews
from app.api.core.availability import salon_zone
from app.api.core.config import settings
from app.api.core.notification_transport import DeliveryResult, OutboundMessage, get_notification_transport
from app.api.core.client_portal_email import KIND as CLIENT_PORTAL_KIND, render_client_portal_login
from app.api.core.password_reset_email import KIND as PASSWORD_RESET_KIND, render_password_reset
from app.api.core.waitlist_email import KIND as WAITLIST_OFFER_KIND, render_waitlist_offer
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.campaign import Campaign
from app.db.models.marketing_consent import MarketingConsent
from app.db.models.message_template import MessageTemplate
from app.db.models.visit import Visit

FALLBACK = "ru"

_SIGN = {
    "en": "Best regards,\nthe {team} team",
    "ru": "С уважением,\nкоманда {team}",
    "cs": "S pozdravem,\ntým {team}",
    "pl": "Z poważaniem,\nzespół {team}",
    "de": "Mit freundlichen Grüßen,\ndas Team von {team}",
}

_TEXTS = {
    "booking_created": {
        "en": (
            "Booking received",
            "Hello {name},\n\nyour booking is reserved for {when}.\nService: {service}\nBusiness: {team}\n\nManage your booking: {link}\n\n{sign}",
        ),
        "ru": (
            "Запись создана",
            "Здравствуйте, {name}!\n\nВаша запись создана на {when}.\nУслуга: {service}\nСалон: {team}\n\nУправление записью: {link}\n\n{sign}",
        ),
        "cs": (
            "Rezervace vytvořena",
            "Dobrý den, {name},\n\nvaše rezervace je vytvořena na {when}.\nSlužba: {service}\nSalon: {team}\n\nSpráva rezervace: {link}\n\n{sign}",
        ),
        "pl": (
            "Rezerwacja utworzona",
            "Dzień dobry, {name},\n\nTwoja rezerwacja została utworzona na {when}.\nUsługa: {service}\nSalon: {team}\n\nZarządzanie rezerwacją: {link}\n\n{sign}",
        ),
        "de": (
            "Buchung erstellt",
            "Guten Tag {name},\n\nIhre Buchung wurde für {when} erstellt.\nLeistung: {service}\nSalon: {team}\n\nBuchung verwalten: {link}\n\n{sign}",
        ),
    },
    "booking_reminder": {
        "en": (
            "Appointment reminder",
            "Hello {name},\n\nthis is a reminder of your appointment on {when}.\nService: {service}\nBusiness: {team}\n\nManage your booking: {link}\n\n{sign}",
        ),
        "ru": (
            "Напоминание о визите",
            "Здравствуйте, {name}!\n\nНапоминаем о вашем визите {when}.\nУслуга: {service}\nСалон: {team}\n\nУправление записью: {link}\n\n{sign}",
        ),
        "cs": (
            "Připomínka návštěvy",
            "Dobrý den, {name},\n\npřipomínáme vaši návštěvu {when}.\nSlužba: {service}\nSalon: {team}\n\nSpráva rezervace: {link}\n\n{sign}",
        ),
        "pl": (
            "Przypomnienie o wizycie",
            "Dzień dobry, {name},\n\nprzypominamy o wizycie {when}.\nUsługa: {service}\nSalon: {team}\n\nZarządzanie rezerwacją: {link}\n\n{sign}",
        ),
        "de": (
            "Terminerinnerung",
            "Guten Tag {name},\n\nwir erinnern Sie an Ihren Termin am {when}.\nLeistung: {service}\nSalon: {team}\n\nBuchung verwalten: {link}\n\n{sign}",
        ),
    },
    "booking_changed": {
        "en": (
            "Your booking was moved",
            "Hello {name},\n\nyour booking has been moved to {when}.\nService: {service}\nBusiness: {team}\n\nManage your booking: {link}\n\n{sign}",
        ),
        "ru": (
            "Запись перенесена",
            "Здравствуйте, {name}!\n\nВаша запись перенесена на {when}.\nУслуга: {service}\nСалон: {team}\n\nУправление записью: {link}\n\n{sign}",
        ),
        "cs": (
            "Rezervace byla přeložena",
            "Dobrý den, {name},\n\nvaše rezervace byla přeložena na {when}.\nSlužba: {service}\nSalon: {team}\n\nSpráva rezervace: {link}\n\n{sign}",
        ),
        "pl": (
            "Rezerwacja została przełożona",
            "Dzień dobry, {name},\n\nTwoja rezerwacja została przełożona na {when}.\nUsługa: {service}\nSalon: {team}\n\nZarządzanie rezerwacją: {link}\n\n{sign}",
        ),
        "de": (
            "Ihre Buchung wurde verschoben",
            "Guten Tag {name},\n\nIhre Buchung wurde auf {when} verschoben.\nLeistung: {service}\nSalon: {team}\n\nBuchung verwalten: {link}\n\n{sign}",
        ),
    },
    "booking_cancelled": {
        "en": (
            "Your booking was cancelled",
            "Hello {name},\n\nyour booking on {when} has been cancelled.\nService: {service}\nBusiness: {team}\n\nThe booking page still shows the details: {link}\n\n{sign}",
        ),
        "ru": (
            "Запись отменена",
            "Здравствуйте, {name}!\n\nВаша запись на {when} отменена.\nУслуга: {service}\nСалон: {team}\n\nДетали записи остаются на странице: {link}\n\n{sign}",
        ),
        "cs": (
            "Rezervace byla zrušena",
            "Dobrý den, {name},\n\nvaše rezervace na {when} byla zrušena.\nSlužba: {service}\nSalon: {team}\n\nPodrobnosti rezervace zůstávají na stránce: {link}\n\n{sign}",
        ),
        "pl": (
            "Rezerwacja została anulowana",
            "Dzień dobry, {name},\n\nTwoja rezerwacja na {when} została anulowana.\nUsługa: {service}\nSalon: {team}\n\nSzczegóły rezerwacji pozostają na stronie: {link}\n\n{sign}",
        ),
        "de": (
            "Ihre Buchung wurde storniert",
            "Guten Tag {name},\n\nIhre Buchung am {when} wurde storniert.\nLeistung: {service}\nSalon: {team}\n\nDie Details der Buchung finden Sie weiterhin auf der Seite: {link}\n\n{sign}",
        ),
    },
}


# what an owner may rewrite (C3), the languages and placeholders a template may use
TEMPLATE_KINDS = tuple(_TEXTS)
TEMPLATE_LANGUAGES = ("en", "ru", "cs", "pl", "de")
TEMPLATE_VARIABLES = ("name", "when", "service", "team", "link", "sign")
# added by the renderer under every automatic message (decision 22.11); the salon text can't drop it
FOOTER = {"en": "Sent from Xtrix", "ru": "Отправлено из Xtrix", "cs": "Odesláno z Xtrix",
          "pl": "Wysłano z Xtrix", "de": "Gesendet mit Xtrix"}
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")


def template_text_valid(text: str) -> bool:
    """Only {known} placeholders and no other braces: nothing for str.format-style tricks to grab."""
    if any(name not in TEMPLATE_VARIABLES for name in _PLACEHOLDER.findall(text)):
        return False
    return "{" not in _PLACEHOLDER.sub("", text) and "}" not in _PLACEHOLDER.sub("", text)


def fill(text: str, values: dict[str, str]) -> str:
    # plain substitution: a value is never parsed again, and an unknown name stays as typed
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), text)


def with_footer(body: str, language: str) -> str:
    return f"{body.rstrip()}\n\n—\n{FOOTER.get(language, FOOTER['en'])}"


def default_template(kind: str, language: str) -> tuple[str, str]:
    return _TEXTS[kind][language]


def salon_template(db: Session, business_id: Optional[int], kind: str, language: str) -> tuple[str, str]:
    """The salon's text for this kind and language, or the built-in one."""
    if business_id is not None:
        row = db.query(MessageTemplate).filter(MessageTemplate.business_id == business_id,
                                               MessageTemplate.kind == kind,
                                               MessageTemplate.language == language).first()
        if row is not None:
            return row.subject, row.body
    return default_template(kind, language)


def sign(language: str, team: str) -> str:
    return _SIGN[language].format(team=team)


# under the reminder in the salon's bot (C2)
_BUTTONS = {
    "en": ("Confirm", "Manage booking"),
    "ru": ("Подтвердить", "Управление записью"),
    "cs": ("Potvrdit", "Spravovat rezervaci"),
    "pl": ("Potwierdź", "Zarządzaj rezerwacją"),
    "de": ("Bestätigen", "Buchung verwalten"),
}


_UNSUBSCRIBE = {
    "en": "You are receiving this because you agreed to marketing emails from {team}. Unsubscribe: {link}",
    "ru": "Вы получили это письмо, потому что согласились на маркетинговые рассылки {team}. Отписаться: {link}",
    "cs": "Tento e-mail dostáváte, protože jste souhlasili s marketingovými e-maily od {team}. Odhlásit odběr: {link}",
    "pl": "Otrzymujesz tę wiadomość, ponieważ wyrażono zgodę na wiadomości marketingowe od {team}. Wypisz się: {link}",
    "de": "Sie erhalten diese E-Mail, weil Sie Marketing-E-Mails von {team} zugestimmt haben. Abmelden: {link}",
}


def marketing_footer(language: Optional[str], team: str, link: str) -> str:
    language = language if language in _UNSUBSCRIBE else FALLBACK
    return _UNSUBSCRIBE[language].replace("{team}", team).replace("{link}", link)


# D6: under a visit email to a client subscribed to the salon's marketing - turns off marketing only
_OPT_OUT = {
    "en": "Unsubscribe from {team} offers: {link}",
    "ru": "Отписаться от предложений {team}: {link}",
    "cs": "Odhlásit nabídky od {team}: {link}",
    "pl": "Wypisz się z ofert {team}: {link}",
    "de": "Angebote von {team} abbestellen: {link}",
}


def _visit_opt_out(db: Session, row: NotificationOutbox, visit: Visit) -> Optional[str]:
    """The unsubscribe link for a visit email, only if the client gets the salon's marketing emails."""
    if row.channel != "email":
        return None
    consent = campaign_service.subscribed_consent(db, row.business_id or visit.business_id, visit.client_id, "email")
    return campaign_service.unsubscribe_link(consent.id) if consent is not None else None


# R21: under a reminder when the salon takes QR bank payments
_BANK_PAYMENT = {
    "en": "Pay by bank transfer: account {iban}, {amount}, variable symbol {vs}.",
    "ru": "Оплата переводом: счёт {iban}, {amount}, вариабильный символ {vs}.",
    "cs": "Platba převodem: účet {iban}, {amount}, variabilní symbol {vs}.",
    "pl": "Płatność przelewem: konto {iban}, {amount}, symbol zmienny {vs}.",
    "de": "Zahlung per Überweisung: Konto {iban}, {amount}, variables Symbol {vs}.",
}
# W44: an EPC transfer carries the visit number as its text, there is no variable symbol
_BANK_PAYMENT_EPC = {
    "en": "Pay by bank transfer: account {iban}, {amount}, reference {vs}.",
    "ru": "Оплата переводом: счёт {iban}, {amount}, назначение платежа {vs}.",
    "cs": "Platba převodem: účet {iban}, {amount}, zpráva pro příjemce {vs}.",
    "pl": "Płatność przelewem: konto {iban}, {amount}, tytuł przelewu {vs}.",
    "de": "Zahlung per Überweisung: Konto {iban}, {amount}, Verwendungszweck {vs}.",
}


class NotificationTemplateError(Exception):
    pass


def _when(value: Optional[str], timezone_name: Optional[str]) -> str:
    if not value:
        return ""
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    zone = salon_zone(timezone_name or "UTC")
    return moment.astimezone(zone).strftime("%d.%m.%Y %H:%M")


format_when = _when


def _manage_link(db: Session, visit: Visit) -> str:
    raw, _token = booking_manage_access.issue_token(db, visit)
    return f"{settings.frontend_url.rstrip('/')}/manage#token={quote(raw, safe='')}"


def _render_visit_sms(db: Session, row: NotificationOutbox, visit: Visit, language: str) -> OutboundMessage:
    payload = row.payload or {}
    link = ""
    if row.kind in sms_templates.KINDS_WITH_LINK:
        raw, _token = booking_manage_access.issue_token(db, visit, short=True)
        link = f"{settings.frontend_url.rstrip('/')}/m#{raw}"
    start = datetime.fromisoformat(payload["start"]) if payload.get("start") else None
    text = sms_templates.visit_text(
        row.kind, language, team=payload.get("business_name") or "", service=payload.get("service_name") or "",
        when=sms_templates.short_when(start, payload.get("business_timezone")), link=link)
    return OutboundMessage(channel=row.channel, recipient=row.recipient, text=text)


def _html(body: str, link: str, *more_links: str) -> str:
    links = [one for one in (link, *more_links) if one]
    paragraphs = []
    for paragraph in body.split("\n\n"):
        escaped = escape(paragraph)
        for one in links:
            escaped = escaped.replace(escape(one), f'<a href="{escape(one, quote=True)}">{escape(one)}</a>')
        paragraphs.append(f"<p>{escaped}</p>")
    return "<html><body>" + "".join(paragraphs) + "</body></html>"


SALON_MESSAGE_KIND = "salon_message"
_SALON_SUBJECT = {"en": "Message from {team}", "ru": "Сообщение от {team}", "cs": "Zpráva od {team}",
                  "pl": "Wiadomość od {team}", "de": "Nachricht von {team}"}


def render_salon_message(row: NotificationOutbox) -> OutboundMessage:
    """A message the owner sent to one client through the assistant (E1): their text, the salon's sign."""
    payload = row.payload or {}
    text = str(payload.get("text") or "").strip()
    if not text:
        raise NotificationTemplateError("salon message is empty")
    language = row.language if row.language in _SIGN else FALLBACK
    team = payload.get("business_name") or "Xtrix"
    subject = str(payload.get("subject") or "").strip() or _SALON_SUBJECT[language].replace("{team}", team)
    body = with_footer(f"{text}\n\n{sign(language, team)}", language)
    return OutboundMessage(channel=row.channel, recipient=row.recipient, subject=subject, text=body,
                           html=_html(body, ""))


def render_campaign(db: Session, row: NotificationOutbox) -> OutboundMessage:
    reason = campaign_service.campaign_delivery_block(db, row)
    if reason is not None:
        raise NotificationTemplateError(f"campaign cannot be sent: {reason}")
    payload = row.payload or {}
    campaign = db.get(Campaign, row.campaign_id)
    consent = db.get(MarketingConsent, payload.get("consent_id"))
    if campaign is None or consent is None:
        raise NotificationTemplateError("campaign is incomplete")
    language = row.language if row.language in _UNSUBSCRIBE else FALLBACK
    team = campaign.business.name if campaign.business else "Xtrix"
    link = campaign_service.unsubscribe_link(consent.id, campaign.id)
    unsubscribe = marketing_footer(language, team, link)
    subject = str(payload.get("subject") or campaign.subject)
    body = str(payload.get("body") or campaign.body)
    name = payload.get("client_name") or ""
    subject = subject.replace("{name}", name).replace("{business}", team)
    body = body.replace("{name}", name).replace("{business}", team)
    text = f"{body}\n\n---\n{unsubscribe}"
    return OutboundMessage(
        channel=row.channel,
        recipient=row.recipient,
        subject=subject,
        text=text,
        html=_html(text, link),
    )


def render_outbox_notification(db: Session, row: NotificationOutbox) -> OutboundMessage:
    if row.channel == notification_push.CHANNEL:
        return notification_push.render(row)
    if row.channel == "telegram" and row.kind == telegram_bot.CODE_KIND:
        return telegram_bot.render_code(db, row)
    if row.channel == "telegram" and row.kind not in _TEXTS:
        # service bot messages are written in the reader's language when queued
        payload = row.payload or {}
        buttons = payload.get("buttons")
        return OutboundMessage(channel="telegram", recipient=row.recipient, text=str(payload.get("text") or ""),
                               data={"buttons": buttons} if buttons else None)
    if row.kind == telegram_join.EMAIL_KIND:
        return telegram_join.render_owner_email(row)
    if row.kind == PASSWORD_RESET_KIND:
        return render_password_reset(db, row)
    if row.kind == login_devices.KIND:
        return login_devices.render(db, row)
    if row.kind == subscription_cancel_mail.KIND:
        return subscription_cancel_mail.render(row)
    if row.kind == subscription_prices.NOTICE_KIND:
        return subscription_prices.render(row)
    if row.kind == CLIENT_PORTAL_KIND:
        return render_client_portal_login(db, row)
    if row.kind == WAITLIST_OFFER_KIND:
        return render_waitlist_offer(db, row)
    if row.kind == campaign_service.KIND:
        return render_campaign(db, row)
    if row.kind == SALON_MESSAGE_KIND:
        return render_salon_message(row)
    if row.kind == visit_reviews.KIND:
        return visit_reviews.render_request(db, row)
    if row.kind == visit_reviews.LOW_KIND:
        return visit_reviews.render_low(db, row)
    if row.kind not in _TEXTS:
        raise NotificationTemplateError(f"unknown notification kind: {row.kind}")
    visit = db.get(Visit, row.visit_id) if row.visit_id else None
    if visit is None:
        raise NotificationTemplateError("notification has no live visit")
    language = row.language if row.language in _SIGN else FALLBACK
    if row.channel == "sms":
        return _render_visit_sms(db, row, visit, language)
    payload = row.payload or {}
    team = payload.get("business_name") or "Xtrix"
    link = _manage_link(db, visit)
    values = {
        "name": payload.get("client_name") or "",
        "when": _when(payload.get("start"), payload.get("business_timezone")),
        "service": payload.get("service_name") or "",
        "team": team,
        "link": link,
        "sign": sign(language, team),
    }
    subject, body = salon_template(db, row.business_id, row.kind, language)
    subject = fill(subject, values)
    body = fill(body, values)
    bank = spd_payment.for_visit(db, visit) if row.kind == "booking_reminder" and row.channel in ("email", "telegram") else None
    if bank is not None:
        # R21: the salon's account, what is left to pay and the visit number; the QR goes into the email only
        wording = _BANK_PAYMENT_EPC if bank.qr_format == "epc" else _BANK_PAYMENT
        body = f"{body.rstrip()}\n\n" + fill(wording[language], {
            "iban": bank.iban, "amount": f"{bank.amount} {bank.currency}", "vs": bank.variable_symbol})
    questionnaire = questionnaire_reminder.questionnaire_link(db, visit) if row.kind == "booking_reminder" else None
    if questionnaire:
        body = f"{body.rstrip()}\n\n{questionnaire_reminder.line(language, questionnaire)}"
    opt_out = _visit_opt_out(db, row, visit)
    if opt_out:
        body = f"{body.rstrip()}\n\n{_OPT_OUT[language].replace('{team}', team).replace('{link}', opt_out)}"
    body = with_footer(body, language)
    if row.channel == "telegram":
        # a chat gets the subject as its first line and no HTML; the reminder asks for a confirmation
        buttons = None
        if row.kind == "booking_reminder":
            confirm, manage = _BUTTONS[language]
            buttons = [[{"text": confirm, "data": f"confirm:{visit.id}"}, {"text": manage, "url": link}]]
        return OutboundMessage(channel="telegram", recipient=row.recipient, subject=subject,
                               text=f"{subject}\n\n{body}", data={"buttons": buttons} if buttons else None)
    data = None
    if row.channel == "whatsapp":
        # outside the 24-hour window the salon's Twilio account sends an approved template with these values (C6)
        from app.api.core import inbox
        data = {"whatsapp": {"kind": row.kind, "window_open": inbox.window_open(db, row.business_id, "whatsapp", row.recipient),
                             "values": {key: values[key] for key in WHATSAPP_VALUES}}}
    html = _html(body, link, opt_out or "", questionnaire or "")
    images: tuple = ()
    png = bank.qr_png() if bank is not None and row.channel == "email" else None
    if png:
        cid = f"spd-{visit.id}"
        images = ((cid, png),)
        html = html.replace("</body>", f'<p><img src="cid:{cid}" alt="QR" width="200" height="200"></p></body>')
    return OutboundMessage(
        channel=row.channel,
        recipient=row.recipient,
        subject=subject,
        text=body,
        html=html,
        data=data,
        images=images,
    )


# what a WhatsApp template may take, in the order the salon gives (C6)
WHATSAPP_VALUES = ("name", "when", "service", "team", "link")
# which notification kinds a WhatsApp template may stand for
WHATSAPP_KINDS = tuple(_TEXTS)


# what a salon says to its clients; these may leave through the salon's own account (C1)
SALON_KINDS = frozenset(_TEXTS) | {campaign_service.KIND, WAITLIST_OFFER_KIND, CLIENT_PORTAL_KIND,
                                    visit_reviews.KIND, SALON_MESSAGE_KIND}


class _Skip:
    """No sender for this row: a salon kind on Telegram must never fall back to the service bot."""

    def __init__(self, name: str, error: str):
        self.name, self._error = name, error

    def send(self, message: OutboundMessage) -> DeliveryResult:
        return DeliveryResult("skipped", self.name, error=self._error)


def _transport_for(db: Session, row: NotificationOutbox):
    transport = get_notification_transport()
    salon_chat = row.channel == "telegram" and row.kind in SALON_KINDS
    # capture and the pilot switch-off stay in front of any salon account
    if transport.name != "live" or row.business_id is None or row.kind not in SALON_KINDS:
        return transport
    salon = channel_accounts.salon_transport(db, row.business_id, row.channel)
    if salon is not None:
        return salon
    from app.api.core import channel_chain
    if channel_chain.is_chain_row(row):
        if not settings.channel_open(row.channel):
            return _Skip(transport.name, "pilot_delivery_disabled")
        if (row.channel == "sms" and sms_balance.platform_ready()
                and not sms_balance.own_account(db, row.business_id)):
            return sms_balance.PlatformSms(db, row)
        # C4: WhatsApp, and SMS of a salon with an account of its own, never fall back to a platform sender
        return _Skip(transport.name, "salon_account_unavailable")
    if salon_chat:
        # a Telegram user id is the same for every bot: the Xtrix bot would reach the same person
        return _Skip(transport.name, "salon_bot_unavailable" if settings.channel_open("telegram") else "pilot_delivery_disabled")
    return transport


def send_outbox_message(db: Session, row: NotificationOutbox) -> DeliveryResult:
    message = render_outbox_notification(db, row)
    result = _transport_for(db, row).send(message)
    if result.error == "push_device_not_registered":
        # committed by the worker together with the row's final status
        notification_push.forget(db, row.recipient)
    return result
