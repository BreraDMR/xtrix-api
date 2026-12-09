"""Review requests after a completed visit (D9).

A few hours after a visit is marked completed the client gets one email: rate the visit 1-5 on our
page, and - for everyone, whatever the rating - the salon's Google review link (decision 22.11, no
gating). A rating of 3 or less is mailed to the salon owner once and shows in the salon's list.

It is a service message about a visit that happened, not marketing: it needs the salon's switch,
not a marketing consent. One request per visit, and a client hears it at most once in 30 days per salon.
"""
import hashlib
import secrets
from datetime import timedelta
from html import escape
from typing import Optional
from urllib.parse import quote

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.api.core import client_contacts, features, notification_preferences
from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.i18n import _
from app.api.core.notification_outbox import enqueue_notification
from app.api.core.notification_transport import OutboundMessage
from app.db.models.business import Business
from app.db.models.client import Client
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.user import User
from app.db.models.visit import Visit
from app.db.models.visit_review import VisitReview

SWITCH = "review_requests_enabled"
KIND = "review_request"
LOW_KIND = "review_low"
LOW = 3
AFTER = timedelta(hours=2)
WINDOW = timedelta(hours=24)  # a visit that ended longer ago than AFTER + WINDOW is not asked any more
CLIENT_PAUSE = timedelta(days=30)
ANSWER_FOR = timedelta(days=30)
FALLBACK = "en"

_REQUEST = {
    "en": ("How was your visit to {team}?",
           "Hello {name},\n\nthank you for visiting {team} ({when}, {service}). How was it? "
           "Rate the visit, it takes a few seconds: {link}"),
    "ru": ("Как прошёл визит в {team}?",
           "Здравствуйте, {name}!\n\nСпасибо, что были в {team} ({when}, {service}). Как всё прошло? "
           "Оцените визит, это пара секунд: {link}"),
    "cs": ("Jak se vám líbila návštěva v {team}?",
           "Dobrý den, {name},\n\nděkujeme za návštěvu v {team} ({when}, {service}). Jak jste byli spokojeni? "
           "Ohodnoťte návštěvu, zabere to pár vteřin: {link}"),
    "pl": ("Jak minęła wizyta w {team}?",
           "Dzień dobry, {name},\n\ndziękujemy za wizytę w {team} ({when}, {service}). Jak było? "
           "Oceń wizytę, to zajmie kilka sekund: {link}"),
    "de": ("Wie war Ihr Besuch bei {team}?",
           "Guten Tag {name},\n\nvielen Dank für Ihren Besuch bei {team} ({when}, {service}). Wie war es? "
           "Bewerten Sie den Besuch, es dauert nur ein paar Sekunden: {link}"),
}
_GOOGLE = {
    "en": "You can also leave a review on Google: {google}",
    "ru": "Можно также оставить отзыв в Google: {google}",
    "cs": "Recenzi můžete napsat i na Googlu: {google}",
    "pl": "Możesz też wystawić opinię w Google: {google}",
    "de": "Sie können auch eine Bewertung bei Google hinterlassen: {google}",
}
_LOW = {
    "en": ("Low rating {rating}/5 from {client}",
           "{client} rated the visit on {when} ({service}) {rating}/5.\nComment: {comment}\n\nClient card: {link}"),
    "ru": ("Низкая оценка {rating}/5 от {client}",
           "{client} оценил(а) визит {when} ({service}) на {rating}/5.\nКомментарий: {comment}\n\nКарточка клиента: {link}"),
    "cs": ("Nízké hodnocení {rating}/5 od {client}",
           "{client} ohodnotil(a) návštěvu {when} ({service}) na {rating}/5.\nKomentář: {comment}\n\nKarta klienta: {link}"),
    "pl": ("Niska ocena {rating}/5 od {client}",
           "{client} ocenił(a) wizytę {when} ({service}) na {rating}/5.\nKomentarz: {comment}\n\nKarta klienta: {link}"),
    "de": ("Niedrige Bewertung {rating}/5 von {client}",
           "{client} hat den Besuch am {when} ({service}) mit {rating}/5 bewertet.\nKommentar: {comment}\n\n"
           "Kundenkarte: {link}"),
}


class ReviewEmailError(Exception):
    pass


def _language(value: Optional[str]) -> str:
    return value if value in _REQUEST else FALLBACK


def _fill(text: str, values: dict) -> str:
    for key, value in values.items():
        text = text.replace("{" + key + "}", str(value))
    return text


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _frontend() -> str:
    base = (settings.frontend_url or "").strip().rstrip("/")
    if not base:
        raise ReviewEmailError("frontend_url is not configured")
    return base


def google_link(db: Session, business_id: int) -> Optional[str]:
    row = notification_preferences.get_settings(db, business_id)
    return row.google_review_url if row is not None else None


def queue_requests(db: Session, now=None) -> int:
    """Queue one request for each completed visit that ended AFTER..AFTER+WINDOW ago in a salon that asks."""
    now = now or utcnow()
    visits = (db.query(Visit).filter(Visit.status == "completed", Visit.date_end.isnot(None),
                                     Visit.date_end <= now - AFTER, Visit.date_end >= now - AFTER - WINDOW,
                                     Visit.deleted_at.is_(None), Visit.archived_at.is_(None))
              .order_by(Visit.date_end, Visit.id).all())
    queued = 0
    for visit in visits:
        if visit.business_id is None or visit.client_id is None:
            continue
        if notification_preferences.message_channel(db, visit.business_id, SWITCH) != "email":
            continue
        if not features.is_enabled(db, visit.business_id, "reviews"):
            continue
        if db.query(VisitReview.id).filter(VisitReview.visit_id == visit.id).first() is not None:
            continue
        recent = db.query(VisitReview.id).filter(VisitReview.business_id == visit.business_id,
                                                 VisitReview.client_id == visit.client_id,
                                                 VisitReview.created_at >= now - CLIENT_PAUSE).first()
        if recent is not None:
            continue
        client = db.get(Client, visit.client_id)
        email = client_contacts.notify_email(client) if client is not None and client.deleted_at is None else None
        if not email:
            continue
        review = VisitReview(business_id=visit.business_id, client_id=visit.client_id, visit_id=visit.id,
                             created_at=now)
        db.add(review)
        db.flush()
        enqueue_notification(db, event_key=f"{KIND}:{visit.id}", kind=KIND, recipient=email,
                             business_id=visit.business_id, visit_id=visit.id, language=_language(client.language),
                             payload={"review_id": review.id})
        queued += 1
    db.commit()
    return queued


def _visit_values(db: Session, visit: Visit, business: Business) -> dict:
    from app.api.core.notification_templates import format_when
    service = visit.service_name or (visit.service.name if visit.service else "")
    return {"when": format_when((visit.date_start or visit.date_end).isoformat(), business.timezone),
            "service": service, "team": business.name}


def _html(text: str, links: list[str]) -> str:
    paragraphs = []
    for paragraph in text.split("\n\n"):
        escaped = escape(paragraph).replace("\n", "<br>")
        for link in links:
            escaped = escaped.replace(escape(link), f'<a href="{escape(link, quote=True)}">{escape(link)}</a>')
        paragraphs.append(f"<p>{escaped}</p>")
    return "<html><body>" + "".join(paragraphs) + "</body></html>"


def render_request(db: Session, row: NotificationOutbox) -> OutboundMessage:
    from app.api.core.notification_templates import sign, with_footer
    review = db.get(VisitReview, (row.payload or {}).get("review_id"))
    if review is None or review.answered_at is not None:
        raise ReviewEmailError("the review request is gone or already answered")
    visit, business = db.get(Visit, review.visit_id), db.get(Business, review.business_id)
    client = db.get(Client, review.client_id)
    if visit is None or business is None or business.deleted_at is not None or client is None:
        raise ReviewEmailError("the visit or salon is gone")
    raw = secrets.token_urlsafe(32)
    review.token_digest = _digest(raw)
    db.commit()
    language = _language(row.language)
    link = f"{_frontend()}/review#token={quote(raw, safe='')}"
    values = {**_visit_values(db, visit, business), "name": client.full_name or "", "link": link}
    subject, body = (_fill(part, values) for part in _REQUEST[language])
    google = google_link(db, business.id)
    if google:
        body += "\n\n" + _fill(_GOOGLE[language], {"google": google})
    text = with_footer(f"{body}\n\n{sign(language, business.name)}", language)
    return OutboundMessage(channel=row.channel, recipient=row.recipient, subject=subject, text=text,
                           html=_html(text, [link] + ([google] if google else [])))


def render_low(db: Session, row: NotificationOutbox) -> OutboundMessage:
    review = db.get(VisitReview, (row.payload or {}).get("review_id"))
    if review is None or review.rating is None:
        raise ReviewEmailError("the review is gone")
    visit, business = db.get(Visit, review.visit_id), db.get(Business, review.business_id)
    client = db.get(Client, review.client_id)
    if visit is None or business is None or client is None:
        raise ReviewEmailError("the visit or salon is gone")
    language = _language(row.language)
    link = f"{_frontend()}/clients/{client.id}"
    values = {**_visit_values(db, visit, business), "client": client.full_name or "", "rating": review.rating,
              "comment": review.comment or "—", "link": link}
    subject, text = (_fill(part, values) for part in _LOW[language])
    return OutboundMessage(channel="email", recipient=row.recipient, subject=subject, text=text,
                           html=_html(text, [link]))


def by_token(db: Session, token: str, locale: str) -> VisitReview:
    review = db.query(VisitReview).filter(VisitReview.token_digest == _digest(token)).first() if token else None
    if review is None or review.created_at < utcnow() - ANSWER_FOR:
        raise HTTPException(status_code=400, detail=_("invalid_review_token", locale))
    return review


def public_view(db: Session, review: VisitReview) -> dict:
    visit, business = db.get(Visit, review.visit_id), db.get(Business, review.business_id)
    if visit is None or business is None or business.deleted_at is not None:
        raise HTTPException(status_code=400, detail=_("invalid_review_token", "en"))
    values = _visit_values(db, visit, business)
    return {"business_name": business.name, "service_name": values["service"], "visit_time": values["when"],
            "google_review_url": google_link(db, business.id), "rating": review.rating, "comment": review.comment}


def answer(db: Session, review: VisitReview, rating: int, comment: Optional[str], locale: str) -> VisitReview:
    """Save (or change) the answer; the first low rating is mailed to the owner."""
    review.rating = rating
    review.comment = (comment or "").strip() or None
    review.answered_at = utcnow()
    if rating <= LOW and review.owner_notified_at is None:
        business = db.get(Business, review.business_id)
        owner = db.get(User, business.owner_user_id) if business is not None and business.owner_user_id else None
        if owner is not None and owner.email:
            enqueue_notification(db, event_key=f"{LOW_KIND}:{review.id}", kind=LOW_KIND, recipient=owner.email,
                                 business_id=review.business_id, user_id=owner.id, language=_language(locale),
                                 payload={"review_id": review.id})
            review.owner_notified_at = utcnow()
    db.commit()
    return review


def salon_list(db: Session, business_id: int, low: bool = False, limit: int = 200) -> list[dict]:
    query = (db.query(VisitReview, Client, Visit)
             .join(Client, Client.id == VisitReview.client_id).join(Visit, Visit.id == VisitReview.visit_id)
             .filter(VisitReview.business_id == business_id, VisitReview.answered_at.isnot(None)))
    if low:
        query = query.filter(VisitReview.rating <= LOW)
    rows = query.order_by(VisitReview.answered_at.desc(), VisitReview.id.desc()).limit(limit).all()
    return [{"id": review.id, "rating": review.rating, "comment": review.comment, "answered_at": review.answered_at,
             "client_id": client.id, "client_name": client.full_name, "visit_id": visit.id,
             "visit_start": visit.date_start, "service_name": visit.service_name or (
                 visit.service.name if visit.service else None)}
            for review, client, visit in rows]
