"""Localized email texts for booking lifecycle notifications.

The outbox stores template variables, not a rendered message: the link is issued when the
message is about to be sent and the raw token only lives in the email, never in the database.
HTML is built by escaping the whole text, so client names and service names cannot inject tags.
"""
from datetime import datetime, timezone
from html import escape
from typing import Optional
from urllib.parse import quote

from sqlalchemy.orm import Session

from app.api.core import booking_manage_access
from app.api.core import campaign_service, channel_accounts, notification_push, telegram_bot, telegram_join
from app.api.core.availability import salon_zone
from app.api.core.config import settings
from app.api.core.notification_transport import DeliveryResult, OutboundMessage, get_notification_transport
from app.api.core.client_portal_email import KIND as CLIENT_PORTAL_KIND, render_client_portal_login
from app.api.core.password_reset_email import KIND as PASSWORD_RESET_KIND, render_password_reset
from app.api.core.waitlist_email import KIND as WAITLIST_OFFER_KIND, render_waitlist_offer
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.campaign import Campaign
from app.db.models.marketing_consent import MarketingConsent
from app.db.models.visit import Visit

FALLBACK = "ru"

_SIGN = {
    "en": "Best regards,\nthe {team} team",
    "ru": "С уважением,\nкоманда {team}",
    "cz": "S pozdravem,\ntým {team}",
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
        "cz": (
            "Rezervace vytvořena",
            "Dobrý den, {name},\n\nvaše rezervace je vytvořena na {when}.\nSlužba: {service}\nSalon: {team}\n\nSpráva rezervace: {link}\n\n{sign}",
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
        "cz": (
            "Připomínka návštěvy",
            "Dobrý den, {name},\n\npřipomínáme vaši návštěvu {when}.\nSlužba: {service}\nSalon: {team}\n\nSpráva rezervace: {link}\n\n{sign}",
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
        "cz": (
            "Rezervace byla přeložena",
            "Dobrý den, {name},\n\nvaše rezervace byla přeložena na {when}.\nSlužba: {service}\nSalon: {team}\n\nSpráva rezervace: {link}\n\n{sign}",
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
        "cz": (
            "Rezervace byla zrušena",
            "Dobrý den, {name},\n\nvaše rezervace na {when} byla zrušena.\nSlužba: {service}\nSalon: {team}\n\nPodrobnosti rezervace zůstávají na stránce: {link}\n\n{sign}",
        ),
    },
}


_UNSUBSCRIBE = {
    "en": "You are receiving this because you agreed to marketing emails from {team}. Unsubscribe: {link}",
    "ru": "Вы получили это письмо, потому что согласились на маркетинговые рассылки {team}. Отписаться: {link}",
    "cz": "Tento e-mail dostáváte, protože jste souhlasili s marketingovými e-maily od {team}. Odhlásit odběr: {link}",
}


def marketing_footer(language: Optional[str], team: str, link: str) -> str:
    language = language if language in _UNSUBSCRIBE else FALLBACK
    return _UNSUBSCRIBE[language].replace("{team}", team).replace("{link}", link)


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


def _manage_link(db: Session, visit: Visit) -> str:
    raw, _token = booking_manage_access.issue_token(db, visit)
    return f"{settings.frontend_url.rstrip('/')}/manage#token={quote(raw, safe='')}"


def _html(body: str, link: str) -> str:
    anchor = f'<a href="{escape(link, quote=True)}">{escape(link)}</a>'
    paragraphs = []
    for paragraph in body.split("\n\n"):
        escaped = escape(paragraph)
        if link:
            escaped = escaped.replace(escape(link), anchor)
        paragraphs.append(f"<p>{escaped}</p>")
    return "<html><body>" + "".join(paragraphs) + "</body></html>"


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
    if row.channel == "telegram":
        # service bot messages are written in the reader's language when queued
        payload = row.payload or {}
        buttons = payload.get("buttons")
        return OutboundMessage(channel="telegram", recipient=row.recipient, text=str(payload.get("text") or ""),
                               data={"buttons": buttons} if buttons else None)
    if row.kind == telegram_join.EMAIL_KIND:
        return telegram_join.render_owner_email(row)
    if row.kind == PASSWORD_RESET_KIND:
        return render_password_reset(db, row)
    if row.kind == CLIENT_PORTAL_KIND:
        return render_client_portal_login(db, row)
    if row.kind == WAITLIST_OFFER_KIND:
        return render_waitlist_offer(db, row)
    if row.kind == campaign_service.KIND:
        return render_campaign(db, row)
    if row.kind not in _TEXTS:
        raise NotificationTemplateError(f"unknown notification kind: {row.kind}")
    visit = db.get(Visit, row.visit_id) if row.visit_id else None
    if visit is None:
        raise NotificationTemplateError("notification has no live visit")
    language = row.language if row.language in _SIGN else FALLBACK
    payload = row.payload or {}
    team = payload.get("business_name") or "Xtrix"
    link = _manage_link(db, visit)
    values = {
        "name": payload.get("client_name") or "",
        "when": _when(payload.get("start"), payload.get("business_timezone")),
        "service": payload.get("service_name") or "",
        "team": team,
        "link": link,
        "sign": _SIGN[language].format(team=team),
    }
    subject, body = _TEXTS[row.kind][language]
    subject = subject.format(**values)
    body = body.format(**values)
    return OutboundMessage(
        channel=row.channel,
        recipient=row.recipient,
        subject=subject,
        text=body,
        html=_html(body, link),
    )


# what a salon says to its clients; these may leave through the salon's own account (C1)
SALON_KINDS = frozenset(_TEXTS) | {campaign_service.KIND, WAITLIST_OFFER_KIND, CLIENT_PORTAL_KIND}


def _transport_for(db: Session, row: NotificationOutbox):
    transport = get_notification_transport()
    # capture and the pilot switch-off stay in front of any salon account
    if transport.name != "live" or row.business_id is None or row.kind not in SALON_KINDS:
        return transport
    return channel_accounts.salon_transport(db, row.business_id, row.channel) or transport


def send_outbox_message(db: Session, row: NotificationOutbox) -> DeliveryResult:
    message = render_outbox_notification(db, row)
    result = _transport_for(db, row).send(message)
    if result.error == "push_device_not_registered":
        # committed by the worker together with the row's final status
        notification_push.forget(db, row.recipient)
    return result
