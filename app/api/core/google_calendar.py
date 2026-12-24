"""H3: a master's visits written into their own Google Calendar - one way, Xtrix -> Google.

The master connects Google with the scope `calendar.app.created` only: Xtrix may make calendars and touch
nothing but them. On connect Xtrix makes a calendar "Xtrix" and puts the master's coming visits there; then
every visit change (an ORM after_flush hook, like the salon webhooks) marks the visit for the worker, which
writes, moves or removes its event. Nothing is read back from Google. Events carry the service and the time,
never the client - the same rule as the ICS link (H2).

The refresh token is AES-GCM encrypted with CHANNEL_ACCOUNT_KEYS, bound to the user. Without a Google OAuth
client (GOOGLE_CALENDAR_CLIENT_ID / _SECRET / _REDIRECT_URI) or without keys the feature is off.
"""
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional, Protocol
from urllib.parse import quote, urlencode

from sqlalchemy import event, inspect, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.api.core import channel_accounts
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.logger import logger
from app.db.models.business import Business
from app.db.models.employee import Employee
from app.db.models.google_calendar import GoogleCalendarEvent, GoogleCalendarLink
from app.db.models.visit import Visit
from app.db.models.visit_item import VisitItem

SCOPE = "https://www.googleapis.com/auth/calendar.app.created"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CALENDAR_API = "https://www.googleapis.com/calendar/v3"
CALENDAR_NAME = "Xtrix"
STATE_TTL_SECONDS = 15 * 60
# on connect: visits from a day back; later changes of any visit are followed
BACKFILL_FROM = timedelta(days=1)
BACKFILL_AHEAD = timedelta(days=180)
BATCH = 50
_BACKOFF_CAP = timedelta(hours=6)
_AAD_VERSION = b"xtrix.google-calendar.v1"
_WATCHED = ("specialist_id", "service_id", "date_start", "date_end", "service_name", "status", "deleted_at")
TIMEOUT_SECONDS = 10


class GoogleAuthRevoked(Exception):
    """Google refused the refresh token (invalid_grant): the master has to connect again."""


class GoogleCalendarApi(Protocol):
    def exchange_code(self, code: str) -> str: ...  # -> refresh token
    def access_token(self, refresh_token: str) -> str: ...
    def create_calendar(self, access: str, summary: str, time_zone: str) -> str: ...
    def put_event(self, access: str, calendar_id: str, event_id: Optional[str], body: dict) -> str: ...
    def delete_event(self, access: str, calendar_id: str, event_id: str) -> None: ...
    def revoke(self, refresh_token: str) -> None: ...


def available() -> bool:
    return bool(settings.google_calendar_client_id and settings.google_calendar_client_secret.get_secret_value()
                and settings.google_calendar_redirect_uri and channel_accounts.keys_available())


def parse_utc(value: str) -> datetime:
    """An API datetime (with Z or an offset, or naive UTC) as naive UTC, the way visits are stored."""
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment.astimezone(timezone.utc).replace(tzinfo=None) if moment.tzinfo else moment


# --- the Google side ------------------------------------------------------------------------------------

class HttpGoogleCalendar:
    """The real Google: OAuth token endpoint and Calendar API v3."""

    def _http(self):
        import httpx
        return httpx.Client(timeout=TIMEOUT_SECONDS)

    def _token(self, form: dict) -> dict:
        with self._http() as http:
            response = http.post(TOKEN_URL, data={
                "client_id": settings.google_calendar_client_id,
                "client_secret": settings.google_calendar_client_secret.get_secret_value(), **form})
        body = response.json() if response.content else {}
        if response.status_code == 400 and body.get("error") == "invalid_grant":
            raise GoogleAuthRevoked(body.get("error_description") or "invalid_grant")
        response.raise_for_status()
        return body

    def exchange_code(self, code: str) -> str:
        body = self._token({"code": code, "grant_type": "authorization_code",
                            "redirect_uri": settings.google_calendar_redirect_uri})
        if not body.get("refresh_token"):
            raise GoogleAuthRevoked("Google gave no refresh token")
        return body["refresh_token"]

    def access_token(self, refresh_token: str) -> str:
        return self._token({"refresh_token": refresh_token, "grant_type": "refresh_token"})["access_token"]

    def _call(self, method: str, access: str, path: str, body: Optional[dict] = None):
        with self._http() as http:
            response = http.request(method, CALENDAR_API + path, json=body,
                                    headers={"Authorization": f"Bearer {access}"})
        if response.status_code in (401, 403):
            raise GoogleAuthRevoked(f"Calendar API {response.status_code}")
        return response

    def create_calendar(self, access: str, summary: str, time_zone: str) -> str:
        response = self._call("POST", access, "/calendars", {"summary": summary, "timeZone": time_zone})
        response.raise_for_status()
        return response.json()["id"]

    def put_event(self, access: str, calendar_id: str, event_id: Optional[str], body: dict) -> str:
        base = f"/calendars/{quote(calendar_id, safe='')}/events"
        if event_id:
            response = self._call("PUT", access, f"{base}/{quote(event_id, safe='')}", body)
            if response.status_code not in (404, 410):  # gone on Google's side: make it again
                response.raise_for_status()
                return response.json()["id"]
        response = self._call("POST", access, base, body)
        response.raise_for_status()
        return response.json()["id"]

    def delete_event(self, access: str, calendar_id: str, event_id: str) -> None:
        response = self._call("DELETE", access,
                              f"/calendars/{quote(calendar_id, safe='')}/events/{quote(event_id, safe='')}")
        if response.status_code not in (404, 410):
            response.raise_for_status()

    def revoke(self, refresh_token: str) -> None:
        with self._http() as http:
            http.post(REVOKE_URL, data={"token": refresh_token})


class FakeGoogleCalendar:
    """The stand-in while there is no Google OAuth client: keeps calendars and events in memory."""

    GOOD_CODE = "good-code"
    REFRESH_TOKEN = "refresh-token-1"

    def __init__(self):
        self.calendars: dict[str, dict] = {}
        self.events: dict[str, dict[str, dict]] = {}
        self.revoked: set[str] = set()
        self.down = False

    def _check(self):
        if self.down:
            raise ConnectionError("Google is down")

    def exchange_code(self, code: str) -> str:
        self._check()
        if code != self.GOOD_CODE:
            raise GoogleAuthRevoked("bad code")
        return self.REFRESH_TOKEN

    def access_token(self, refresh_token: str) -> str:
        self._check()
        if refresh_token in self.revoked:
            raise GoogleAuthRevoked("invalid_grant")
        return "access-" + refresh_token

    def create_calendar(self, access: str, summary: str, time_zone: str) -> str:
        self._check()
        calendar_id = f"cal-{len(self.calendars) + 1}@group.calendar.google.com"
        self.calendars[calendar_id] = {"summary": summary, "timeZone": time_zone}
        self.events[calendar_id] = {}
        return calendar_id

    def put_event(self, access: str, calendar_id: str, event_id: Optional[str], body: dict) -> str:
        self._check()
        events = self.events[calendar_id]
        event_id = event_id if event_id in events else f"ev{sum(map(len, self.events.values())) + 1}"
        events[event_id] = body
        return event_id

    def delete_event(self, access: str, calendar_id: str, event_id: str) -> None:
        self._check()
        self.events.get(calendar_id, {}).pop(event_id, None)

    def revoke(self, refresh_token: str) -> None:
        self.revoked.add(refresh_token)

    def events_of(self, calendar_id: str) -> list[dict]:
        return list(self.events.get(calendar_id, {}).values())

    def all_events(self) -> list[dict]:
        return [body for events in self.events.values() for body in events.values()]


def api() -> GoogleCalendarApi:
    return HttpGoogleCalendar()


# --- the connect handshake ------------------------------------------------------------------------------

def _state_signature(payload: str) -> str:
    key = hashlib.sha256(b"google-calendar-state|" + settings.jwt_secret.encode()).digest()
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()[:32]


def make_state(user_id: int, now: Optional[float] = None) -> str:
    payload = f"{user_id}.{int((now or time.time()) + STATE_TTL_SECONDS)}.{secrets.token_urlsafe(8)}"
    return f"{payload}.{_state_signature(payload)}"


def state_is_valid(state: str, user_id: int, now: Optional[float] = None) -> bool:
    payload, _sep, signature = (state or "").rpartition(".")
    if not payload or not hmac.compare_digest(signature, _state_signature(payload)):
        return False
    owner, _sep, rest = payload.partition(".")
    expires = rest.partition(".")[0]
    return owner == str(user_id) and expires.isdigit() and int(expires) >= (now or time.time())


def authorization_url(user_id: int) -> str:
    return AUTH_URL + "?" + urlencode({
        "client_id": settings.google_calendar_client_id, "redirect_uri": settings.google_calendar_redirect_uri,
        "response_type": "code", "scope": SCOPE, "access_type": "offline", "prompt": "consent",
        "include_granted_scopes": "false", "state": make_state(user_id)})


# --- the token at rest ----------------------------------------------------------------------------------

def _aad(key_id: str, user_id: int) -> bytes:
    return b"|".join((_AAD_VERSION, key_id.encode(), str(user_id).encode()))


def _seal(link: GoogleCalendarLink, refresh_token: str) -> None:
    key = channel_accounts._keyring()[0]
    nonce = os.urandom(12)
    link.key_id, link.nonce = key.key_id, nonce
    link.ciphertext = channel_accounts._aesgcm(key.secret).encrypt(
        nonce, json.dumps({"refresh_token": refresh_token}).encode(), _aad(key.key_id, link.user_id))


def _refresh_token(link: GoogleCalendarLink) -> str:
    keys = {key.key_id: key for key in channel_accounts._keyring()}
    key = keys.get(link.key_id)
    if key is None:
        raise channel_accounts.ChannelKeysUnavailable("The key this link was saved with is gone")
    plaintext = channel_accounts._aesgcm(key.secret).decrypt(bytes(link.nonce), bytes(link.ciphertext),
                                                             _aad(key.key_id, link.user_id))
    return json.loads(plaintext)["refresh_token"]


def _time_zone(db: Session, user_id: int) -> str:
    business = db.execute(select(Business).where(Business.owner_user_id == user_id)).scalars().first()
    if business is None:
        business = db.execute(select(Business).join(Employee, Employee.business_id == Business.id)
                              .where(Employee.employee_user_id == user_id)).scalars().first()
    return (business.timezone if business else None) or "UTC"


def _visits_of(user_id: int):
    mine = select(VisitItem.visit_id).where(VisitItem.specialist_id == user_id)
    return or_(Visit.specialist_id == user_id, Visit.id.in_(mine))


def connect(db: Session, user_id: int, code: str, google: Optional[GoogleCalendarApi] = None) -> GoogleCalendarLink:
    """Trade the code for a refresh token, make the "Xtrix" calendar and queue the coming visits. Commits."""
    google = google or api()
    refresh = google.exchange_code(code)
    calendar_id = google.create_calendar(google.access_token(refresh), CALENDAR_NAME, _time_zone(db, user_id))
    old = db.execute(select(GoogleCalendarLink).where(GoogleCalendarLink.user_id == user_id)).scalar_one_or_none()
    if old is not None:  # a fresh calendar: the old map points into the previous one
        db.delete(old)
        db.flush()
    link = GoogleCalendarLink(user_id=user_id, calendar_id=calendar_id, status="active")
    _seal(link, refresh)
    db.add(link)
    db.flush()
    now = utcnow()
    visit_ids = db.execute(select(Visit.id).where(
        _visits_of(user_id), Visit.deleted_at.is_(None), Visit.status != "cancelled",
        Visit.date_start >= now - BACKFILL_FROM, Visit.date_start <= now + BACKFILL_AHEAD)).scalars().all()
    for visit_id in visit_ids:
        db.add(GoogleCalendarEvent(link_id=link.id, visit_id=visit_id, pending=True))
    db.commit()
    return link


def disconnect(db: Session, user_id: int, google: Optional[GoogleCalendarApi] = None) -> None:
    """Forget the link and its events; hand the grant back to Google if it still opens. Commits.
    The "Xtrix" calendar stays in the master's Google: it is theirs to delete."""
    link = db.execute(select(GoogleCalendarLink).where(GoogleCalendarLink.user_id == user_id)).scalar_one_or_none()
    if link is None:
        return
    try:
        (google or api()).revoke(_refresh_token(link))
    except Exception as exc:  # a dead grant or a lost key: nothing to hand back
        logger.info(f"Google Calendar revoke skipped for user {user_id}: {type(exc).__name__}")
    db.delete(link)
    db.commit()


# --- queueing -------------------------------------------------------------------------------------------

def _changed(visit: Visit) -> bool:
    state = inspect(visit)
    return any(state.attrs[name].history.has_changes() for name in _WATCHED)


@event.listens_for(Session, "after_flush")
def _mark_changed_visits(session: Session, _flush_context) -> None:
    visits: dict[int, set[int]] = {}

    def note(visit_id, *masters):
        visits.setdefault(visit_id, set()).update(m for m in masters if m)

    for obj in list(session.new) + list(session.dirty) + list(session.deleted):
        if isinstance(obj, Visit) and obj.id is not None and obj not in session.deleted and (
                obj in session.new or _changed(obj)):
            old = inspect(obj).attrs.specialist_id.history.deleted or ()
            note(obj.id, obj.specialist_id, *old)
        elif isinstance(obj, VisitItem) and obj.visit_id is not None:
            old = inspect(obj).attrs.specialist_id.history.deleted or ()
            note(obj.visit_id, obj.specialist_id, *old)
    if not visits:
        return
    connection = session.connection()
    masters = set().union(*visits.values())
    known = {row.visit_id for row in connection.execute(
        select(GoogleCalendarEvent.visit_id).where(GoogleCalendarEvent.visit_id.in_(visits)))}
    links = {} if not masters else dict(connection.execute(
        select(GoogleCalendarLink.user_id, GoogleCalendarLink.id)
        .where(GoogleCalendarLink.user_id.in_(masters), GoogleCalendarLink.status == "active")).all())
    if not links and not known:
        return
    now = utcnow()
    rows = [{"link_id": links[master], "visit_id": visit_id, "pending": True, "attempts": 0,
             "next_attempt_at": None, "created_at": now, "updated_at": now}
            for visit_id, owners in visits.items() for master in owners if master in links]
    if rows:
        statement = pg_insert(GoogleCalendarEvent).values(rows)
        connection.execute(statement.on_conflict_do_update(
            constraint="uq_google_calendar_events_link_visit",
            set_={"pending": True, "attempts": 0, "next_attempt_at": None, "updated_at": now}))
    if known:
        # a master who lost the visit still has its event: their row has to look again
        connection.execute(GoogleCalendarEvent.__table__.update()
                           .where(GoogleCalendarEvent.visit_id.in_(known))
                           .values(pending=True, attempts=0, next_attempt_at=None, updated_at=now))


# --- the worker -----------------------------------------------------------------------------------------

def _event_body(db: Session, visit: Visit, user_id: int) -> Optional[dict]:
    """What the master's event should be, or None when the visit is no longer theirs to show."""
    from app.api.v1.endpoints.calendar_feed import _my_part

    if visit is None or visit.deleted_at is not None or visit.status == "cancelled":
        return None
    start, end, summary = _my_part(visit, user_id)
    if start is None:
        return None
    business = db.get(Business, visit.business_id) if visit.business_id else None
    return {
        "summary": summary or CALENDAR_NAME,
        "description": business.name if business else CALENDAR_NAME,
        "start": {"dateTime": start.isoformat() + "Z"},
        "end": {"dateTime": end.isoformat() + "Z"},
        "status": "tentative" if visit.status == "planned" else "confirmed",
        "extendedProperties": {"private": {"xtrix_visit_id": str(visit.id)}},
    }


def sync_pending(db: Session, *, api: Optional[GoogleCalendarApi] = None, limit: int = BATCH,
                 now: Optional[datetime] = None) -> dict:
    google = api or globals()["api"]()
    now = now or utcnow()
    stats = {"written": 0, "removed": 0, "retried": 0}
    rows = (db.query(GoogleCalendarEvent).join(GoogleCalendarLink, GoogleCalendarLink.id == GoogleCalendarEvent.link_id)
            .filter(GoogleCalendarEvent.pending.is_(True), GoogleCalendarLink.status == "active",
                    or_(GoogleCalendarEvent.next_attempt_at.is_(None), GoogleCalendarEvent.next_attempt_at <= now))
            .order_by(GoogleCalendarEvent.id).limit(limit).with_for_update(of=GoogleCalendarEvent, skip_locked=True)
            .all())
    tokens: dict[int, str] = {}
    dead: set[int] = set()
    for row in rows:
        link = db.get(GoogleCalendarLink, row.link_id)
        if link.id in dead:
            continue
        body = _event_body(db, db.get(Visit, row.visit_id), link.user_id)
        try:
            if link.id not in tokens:
                tokens[link.id] = google.access_token(_refresh_token(link))
            access = tokens[link.id]
            if body is not None:
                row.event_id = google.put_event(access, link.calendar_id, row.event_id, body)
                row.pending, row.attempts, row.next_attempt_at = False, 0, None
                stats["written"] += 1
            else:
                if row.event_id:
                    google.delete_event(access, link.calendar_id, row.event_id)
                db.delete(row)
                stats["removed"] += 1
            link.last_error = None
        except GoogleAuthRevoked as exc:
            link.status, link.last_error = "revoked", str(exc)[:200]
            dead.add(link.id)
        except Exception as exc:  # Google's trouble: try again later
            row.attempts += 1
            row.next_attempt_at = now + min(timedelta(minutes=2 ** (row.attempts - 1)), _BACKOFF_CAP)
            link.last_error = type(exc).__name__
            stats["retried"] += 1
    db.commit()
    return stats


def run_scheduled() -> dict:
    if not available():
        return {"skipped": True}
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        return sync_pending(db)
    except Exception as exc:
        logger.error(f"Google Calendar round failed: {exc}", exc_info=True)
        db.rollback()
        return {"error": type(exc).__name__}
    finally:
        db.close()
