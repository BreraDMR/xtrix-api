"""R19: recognise the device a sign-in comes from and tell the account owner about a new one.

The web app keeps a random id in local storage and sends it as X-Device-Id; without it the
browser's user agent stands in. Only a keyed hash of that value is stored, next to a short
label ("Chrome on macOS") the owner can read in the session list and in the email.
"""
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from html import escape
from urllib.parse import urlsplit

from fastapi import Request
from sqlalchemy.orm import Session

from app.api.core.config import settings
from app.api.core.logger import get_logger
from app.api.core.notification_outbox import enqueue_notification
from app.api.core.notification_transport import OutboundMessage
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.refresh_token import RefreshToken
from app.db.models.user import User

KIND = "new_device_login"
FALLBACK = "en"
HEADER = "X-Device-Id"
logger = get_logger("login_devices")


@dataclass(frozen=True)
class Device:
    key: str
    label: str | None
    ip: str | None = None


_OS = (
    ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
    ("Mac OS X", "macOS"), ("Macintosh", "macOS"), ("CrOS", "ChromeOS"), ("Linux", "Linux"),
)
# order matters: Edge and Opera also say Chrome, Chrome also says Safari
_BROWSERS = (
    ("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("FxiOS/", "Firefox"),
    ("CriOS/", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"),
)


def label(user_agent: str | None) -> str | None:
    agent = (user_agent or "").strip()
    if not agent:
        return None
    system = next((name for mark, name in _OS if mark in agent), None)
    browser = next((name for mark, name in _BROWSERS if mark in agent), None)
    if browser and system:
        return f"{browser} on {system}"
    if browser or system:
        return browser or system
    # an app or a script: its own first word ("okhttp/4.12", "Xtrix/2.3") is the best we have
    return re.split(r"[\s;(]", agent, maxsplit=1)[0][:60] or None


def from_request(request: Request, ip: str | None = None) -> Device:
    agent = request.headers.get("User-Agent") or ""
    sent = (request.headers.get(HEADER) or "").strip()[:200]
    return Device(key=f"id:{sent}" if sent else f"ua:{agent[:400]}", label=label(agent), ip=ip)


def fingerprint(user_id: int, device: Device) -> str:
    message = f"{user_id}:{device.key}".encode()
    return hmac.new(settings.jwt_secret.encode(), message, hashlib.sha256).hexdigest()


def is_new(db: Session, user_id: int, digest: str, *, besides: int | None = None) -> bool:
    """True only when the account has signed in before and never from this device.

    The very first sign-in is not news. Expired rows are cleaned up after a while, so a device
    not used for a month is new again; that errs on the side of telling the owner."""
    rows = db.query(RefreshToken.id).filter(RefreshToken.user_id == user_id)
    if besides is not None:
        rows = rows.filter(RefreshToken.id != besides)
    if rows.first() is None:
        return False
    return rows.filter(RefreshToken.device_hash == digest).first() is None


_TEXTS = {
    "en": (
        "New sign-in to your Xtrix account",
        "Hello {name},\n\nyour Xtrix account was just signed in from a device it hasn't used before:\n\n"
        "{device}\n{when}{address}\n\n"
        "If this was you, there is nothing to do. If not, end that session and change your password here:\n\n"
        "{link}\n\n{sign}",
        "The Xtrix team",
        "Unknown device",
        "Address: {ip}",
    ),
    "ru": (
        "Новый вход в аккаунт Xtrix",
        "Здравствуйте, {name}!\n\nВ ваш аккаунт Xtrix только что вошли с устройства, которого раньше не было:\n\n"
        "{device}\n{when}{address}\n\n"
        "Если это были вы, ничего делать не нужно. Если нет — завершите этот сеанс и смените пароль здесь:\n\n"
        "{link}\n\n{sign}",
        "Команда Xtrix",
        "Неизвестное устройство",
        "Адрес: {ip}",
    ),
    "cs": (
        "Nové přihlášení k účtu Xtrix",
        "Dobrý den, {name},\n\nk vašemu účtu Xtrix se právě někdo přihlásil ze zařízení, které dosud nepoužíval:\n\n"
        "{device}\n{when}{address}\n\n"
        "Pokud jste to byli vy, není třeba nic dělat. Pokud ne, ukončete tuto relaci a změňte heslo zde:\n\n"
        "{link}\n\n{sign}",
        "Tým Xtrix",
        "Neznámé zařízení",
        "Adresa: {ip}",
    ),
    "pl": (
        "Nowe logowanie do konta Xtrix",
        "Dzień dobry, {name},\n\nna Państwa konto Xtrix właśnie zalogowano się z urządzenia, którego wcześniej nie używano:\n\n"
        "{device}\n{when}{address}\n\n"
        "Jeśli to Państwo, nic nie trzeba robić. Jeśli nie, prosimy zakończyć tę sesję i zmienić hasło tutaj:\n\n"
        "{link}\n\n{sign}",
        "Zespół Xtrix",
        "Nieznane urządzenie",
        "Adres: {ip}",
    ),
    "de": (
        "Neue Anmeldung bei Ihrem Xtrix-Konto",
        "Guten Tag {name},\n\nbei Ihrem Xtrix-Konto hat sich gerade ein Gerät angemeldet, das bisher nicht verwendet wurde:\n\n"
        "{device}\n{when}{address}\n\n"
        "Wenn Sie das waren, ist nichts zu tun. Wenn nicht, beenden Sie diese Sitzung und ändern Sie hier Ihr Passwort:\n\n"
        "{link}\n\n{sign}",
        "Das Xtrix-Team",
        "Unbekanntes Gerät",
        "Adresse: {ip}",
    ),
}


def queue_new_device_email(db: Session, user: User, token: RefreshToken, device: Device,
                           language: str | None) -> str | None:
    if not user.email:
        return None
    row = enqueue_notification(
        db,
        event_key=f"user:{user.id}:new_device:{secrets.token_hex(12)}",
        kind=KIND,
        recipient=user.email,
        user_id=user.id,
        language=language if language in _TEXTS else None,
        payload={
            "device": token.device,
            "ip": device.ip,
            "at": (token.signed_in_at or token.created_at).strftime("%Y-%m-%d %H:%M UTC"),
        },
    )
    return row.event_key


def after_sign_in(db: Session, user: User, token: RefreshToken, device: Device,
                  language: str | None) -> str | None:
    """Stamp the new session with its device; queue the email when the device is new.
    Returns the outbox key to deliver after the response. The caller commits."""
    db.flush()  # the new row needs its id to be left out of the "seen before" check
    digest = fingerprint(user.id, device)
    token.device = device.label
    token.device_hash = digest
    if not is_new(db, user.id, digest, besides=token.id):
        return None
    logger.info(f"Sign-in from a new device for user_id={user.id}")
    return queue_new_device_email(db, user, token, device, language)


def _profile_link() -> str:
    base = (settings.frontend_url or "").strip().rstrip("/")
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("frontend_url is not configured")
    return f"{base}/app/settings#settings-sessions"


def render(db: Session, row: NotificationOutbox) -> OutboundMessage:
    user = db.get(User, row.user_id) if row.user_id else None
    if user is None or user.deleted_at is not None:
        raise ValueError("sign-in user not found")
    language = row.language if row.language in _TEXTS else FALLBACK
    subject, body, sign, unknown, address = _TEXTS[language]
    payload = row.payload or {}
    link = _profile_link()
    text = body.format(
        name=user.full_name or "",
        device=payload.get("device") or unknown,
        when=payload.get("at") or "",
        address=("\n" + address.format(ip=payload["ip"])) if payload.get("ip") else "",
        link=link,
        sign=sign,
    )
    anchor = f'<a href="{escape(link, quote=True)}">{escape(link)}</a>'
    html = "".join(
        "<p>" + escape(part).replace(escape(link), anchor).replace("\n", "<br>") + "</p>"
        for part in text.split("\n\n")
    )
    return OutboundMessage(channel="email", recipient=row.recipient, subject=subject, text=text,
                           html=f"<html><body>{html}</body></html>")
