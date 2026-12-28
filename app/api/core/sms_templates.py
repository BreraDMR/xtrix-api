"""Short SMS texts for visit messages (XT-1227).

SMS are paid by the part, so a text is written for the phone, not cut out of the e-mail: the salon's name first
(the sender may be a number nobody knows), the time, a short link. No signature, no bank details, no
questionnaire, and the salon's own e-mail templates don't apply. Of the wordings - with the service, without it,
with a shorter salon name - the first one that goes out as a single part wins.
"""
from datetime import datetime, timezone
from typing import Callable, Optional

from app.api.core.availability import salon_zone
from app.api.core.notification_transport import billed_parts

# with a service, without it. Cyrillic has 70 characters a part and the link takes 35, so Russian is a few words
_TEXTS = {
    "booking_created": {
        "en": ("{team}: you are booked for {when}, {service}. Manage: {link}",
               "{team}: you are booked for {when}. Manage: {link}"),
        "ru": ("{team}: запись {when}, {service} {link}", "{team}: запись {when} {link}"),
        "cs": ("{team}: máte rezervaci {when}, {service}. Změnit: {link}",
               "{team}: máte rezervaci {when}. Změnit: {link}"),
        "pl": ("{team}: masz rezerwację {when}, {service}. Zmień: {link}",
               "{team}: masz rezerwację {when}. Zmień: {link}"),
        "de": ("{team}: Ihr Termin ist gebucht, {when}, {service}. Ändern: {link}",
               "{team}: Ihr Termin ist gebucht, {when}. Ändern: {link}"),
    },
    "booking_reminder": {
        "en": ("{team}: reminder of your visit {when}, {service}. Confirm or change: {link}",
               "{team}: reminder of your visit {when}. Confirm or change: {link}"),
        "ru": ("{team}: визит {when}, {service} {link}", "{team}: визит {when} {link}"),
        "cs": ("{team}: připomínáme návštěvu {when}, {service}. Potvrdit nebo změnit: {link}",
               "{team}: připomínáme návštěvu {when}. Potvrdit nebo změnit: {link}"),
        "pl": ("{team}: przypominamy o wizycie {when}, {service}. Potwierdź lub zmień: {link}",
               "{team}: przypominamy o wizycie {when}. Potwierdź lub zmień: {link}"),
        "de": ("{team}: Erinnerung an Ihren Termin {when}, {service}. Bestätigen oder ändern: {link}",
               "{team}: Erinnerung an Ihren Termin {when}. Bestätigen oder ändern: {link}"),
    },
    "booking_changed": {
        "en": ("{team}: your visit was moved to {when}, {service}. Manage: {link}",
               "{team}: your visit was moved to {when}. Manage: {link}"),
        "ru": ("{team}: перенос {when}, {service} {link}", "{team}: перенос {when} {link}"),
        "cs": ("{team}: návštěva přesunuta na {when}, {service}. Změnit: {link}",
               "{team}: návštěva přesunuta na {when}. Změnit: {link}"),
        "pl": ("{team}: wizyta przełożona na {when}, {service}. Zmień: {link}",
               "{team}: wizyta przełożona na {when}. Zmień: {link}"),
        "de": ("{team}: Ihr Termin wurde verschoben auf {when}, {service}. Ändern: {link}",
               "{team}: Ihr Termin wurde verschoben auf {when}. Ändern: {link}"),
    },
    # nothing left to manage, so no link and no token for it
    "booking_cancelled": {
        "en": ("{team}: your visit {when}, {service}, was cancelled.", "{team}: your visit {when} was cancelled."),
        "ru": ("{team}: визит {when}, {service}, отменён.", "{team}: визит {when} отменён."),
        "cs": ("{team}: návštěva {when}, {service}, byla zrušena.", "{team}: návštěva {when} byla zrušena."),
        "pl": ("{team}: wizyta {when}, {service}, została anulowana.", "{team}: wizyta {when} została anulowana."),
        "de": ("{team}: Ihr Termin {when}, {service}, wurde storniert.", "{team}: Ihr Termin {when} wurde storniert."),
    },
}
# a freed time from the waiting list: an offer to confirm, not a booking
_OFFER = {
    "en": ("{team}: a time is free {when}, {service}. Confirm by {until}: {link}",
           "{team}: a time is free {when}. Confirm by {until}: {link}"),
    "ru": ("{team}: свободно {when}, {service}. Подтвердите до {until}: {link}",
           "{team}: свободно {when}. Подтвердите до {until}: {link}"),
    "cs": ("{team}: uvolnil se termín {when}, {service}. Potvrďte do {until}: {link}",
           "{team}: uvolnil se termín {when}. Potvrďte do {until}: {link}"),
    "pl": ("{team}: zwolnił się termin {when}, {service}. Potwierdź do {until}: {link}",
           "{team}: zwolnił się termin {when}. Potwierdź do {until}: {link}"),
    "de": ("{team}: Termin frei {when}, {service}. Bestätigen bis {until}: {link}",
           "{team}: Termin frei {when}. Bestätigen bis {until}: {link}"),
}
KINDS_WITH_LINK = frozenset(kind for kind, texts in _TEXTS.items() if "{link}" in texts["en"][0])
# a shorter name than this no longer tells who writes
_MIN_TEAM = 5


def _clean(value: Optional[str]) -> str:
    return " ".join((value or "").split())


def short_when(value: Optional[datetime], timezone_name: Optional[str]) -> str:
    """29.12. 14:30 in the salon's time zone; the year is never in doubt for a visit."""
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(salon_zone(timezone_name or "UTC")).strftime("%d.%m. %H:%M")


def fit(team: str, service: str, write: Callable[[str, str], str]) -> str:
    """The fullest text that is still one part; `write(team, service)` makes one, service "" - without it.

    When nothing fits (a very long address), the cheapest wording, the fuller one of equals.
    """
    team, service = _clean(team) or "Xtrix", _clean(service)
    variants = ([write(team, service)] if service else []) + [write(team, "")]
    for text in variants:
        if billed_parts(text) == 1:
            return text
    for size in range(len(team) - 1, min(_MIN_TEAM, len(team)) - 1, -1):
        text = write(team[:size].rstrip(" ,.-"), "")
        if billed_parts(text) == 1:
            return text
    return min(variants, key=billed_parts)


def _write(texts: tuple[str, str], team: str, service: str, **values: str) -> str:
    full, plain = texts
    return fit(team, service, lambda name, what: (full if what else plain).format(team=name, service=what, **values))


def visit_text(kind: str, language: str, *, team: str, service: str, when: str, link: str = "") -> str:
    return _write(_TEXTS[kind][language], team, service, when=when, link=link)


def offer_text(language: str, *, team: str, service: str, when: str, until: str, link: str) -> str:
    return _write(_OFFER[language], team, service, when=when, until=until, link=link)
