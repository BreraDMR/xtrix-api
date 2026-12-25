"""Which language a new client's messages start in, when nobody picked one.

The salon's language wins: the owner's UI language from preferences (there is no separate
salon setting). A solo specialist has no salon, so their own UI language is next, then the
language of the request, and English when nothing is known - same fallback as the public
booking page.

Before all that, a foreign phone number speaks for itself: a +48 client of a Prague salon gets
Polish, a +49 one German. Only foreign ones - a +420 client of a Prague salon keeps the salon's
language, because a Russian-speaking salon in Prague serves many Russian speakers with Czech
numbers. Where the salon is comes from its time zone; a salon without one known here (UTC, a solo
specialist) gets no guess from the phone at all.
"""
from typing import Optional

from sqlalchemy.orm import Session

from app.api.core.i18n import SUPPORTED_LOCALES, normalize_locale
from app.db.models.user import User
from app.db.models.user_preferences import UserPreferences
from app.api.core.permissions import salon_owner_clause
from app.db.models.business import Business

# country calling code -> the language we have for it. Left out on purpose: +380 (Ukrainian is not
# one of ours, and Russian is not a safe guess), +41 (four languages), +32 (French or Dutch)
PHONE_LANGUAGES = {
    "420": "cs", "421": "cs",  # Slovak readers get Czech, the closest we have
    "48": "pl",
    "49": "de", "43": "de", "423": "de",
    "7": "ru", "375": "ru",
    "44": "en", "353": "en", "1": "en", "61": "en", "64": "en",
}

# salon time zone -> its country calling code, to tell a foreign number from a local one
TIMEZONE_CALLING_CODES = {
    "Europe/Prague": "420", "Europe/Bratislava": "421", "Europe/Warsaw": "48",
    "Europe/Berlin": "49", "Europe/Busingen": "49", "Europe/Vienna": "43", "Europe/Vaduz": "423",
    "Europe/Zurich": "41", "Europe/London": "44", "Europe/Dublin": "353", "Europe/Moscow": "7",
    "Europe/Minsk": "375", "Europe/Kyiv": "380", "Europe/Kiev": "380", "Europe/Budapest": "36",
    "Europe/Bucharest": "40", "Europe/Sofia": "359", "Europe/Copenhagen": "45",
    "Europe/Stockholm": "46", "Europe/Oslo": "47", "Europe/Paris": "33", "Europe/Madrid": "34",
    "Europe/Rome": "39", "Europe/Amsterdam": "31", "Europe/Brussels": "32", "Europe/Lisbon": "351",
    "Europe/Ljubljana": "386", "Europe/Zagreb": "385", "Europe/Vilnius": "370", "Europe/Riga": "371",
    "Europe/Tallinn": "372", "Europe/Helsinki": "358", "Europe/Athens": "30",
}


def calling_code(phone: Optional[str]) -> Optional[str]:
    """The country calling code of a number in international form (+…), None for local numbers."""
    text = (phone or "").strip()
    if not text.startswith("+"):
        return None
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) < 8:
        return None
    for size in (3, 2, 1):
        if digits[:size] in PHONE_LANGUAGES or digits[:size] in TIMEZONE_CALLING_CODES.values():
            return digits[:size]
    return None


def phone_language(phone: Optional[str], salon_timezone: Optional[str]) -> Optional[str]:
    """The language of a foreign number for a salon in this time zone; None = no guess."""
    home = TIMEZONE_CALLING_CODES.get(salon_timezone or "")
    code = calling_code(phone)
    if not home or not code or code == home:
        return None
    return PHONE_LANGUAGES.get(code)


def salon_timezone(db: Session, business_id: Optional[int]) -> Optional[str]:
    if not business_id:
        return None
    row = db.query(Business.timezone).filter(Business.id == business_id).first()
    return row[0] if row else None


def _ui_language(db: Session, user_id: Optional[int]) -> Optional[str]:
    if not user_id:
        return None
    prefs = db.query(UserPreferences.language).filter(UserPreferences.user_id == user_id).first()
    language = prefs[0] if prefs else None
    return language if language in SUPPORTED_LOCALES else None


def salon_language(db: Session, business_id: Optional[int]) -> Optional[str]:
    if not business_id:
        return None
    owner = (
        db.query(User.id)
        .filter(salon_owner_clause(business_id), User.role == "business_owner", User.deleted_at.is_(None))
        .order_by(User.id)
        .first()
    )
    return _ui_language(db, owner[0]) if owner else None


def default_client_language(
    db: Session, business_id: Optional[int], user: Optional[User] = None, locale: Optional[str] = None,
    phone: Optional[str] = None,
) -> str:
    return (
        (phone_language(phone, salon_timezone(db, business_id)) if phone else None)
        or salon_language(db, business_id)
        or _ui_language(db, getattr(user, "id", None))
        or normalize_locale(locale)
    )
