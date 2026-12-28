"""A look at the model's plan before the person sees it (duty plan item 8).

The executor is still the real guard - this only stops us from showing steps that can't work or
that are obviously off, and turns them into a plain question instead:

- ids that aren't in the user's own salon (or don't exist) - the step is dropped, and so is every
  step built on its ref. Usually that's a prompt injection or a made-up id.
- a time with the wrong summer/winter offset for that date ("10:00+02:00" on 27.10 in Prague):
  the person said 10:00, so we keep the wall clock and take the salon's offset for that day.
  A plain UTC time (or any offset the salon never uses) is a real instant and stays as it is.
- a booking or reschedule that's already in the past, beyond a short grace - dropped with a question.
- a booking or reschedule onto a time the master already has taken - dropped, and the question says so
  and offers the next free times, instead of failing after the person confirmed.
- a find_client that finds nobody, or several people - the executor would fail on it after the person
  confirmed, so it becomes "nobody called X" or "which one: A, B?" right away.
- a new client card for somebody who looks like a client already there ("Kuzněcovová" next to
  "Кузнецова") - asked first, unless the person said it's someone new or gave their own contact.
- a request to move a visit that the model turned into a new booking for a client who already has
  one - asked "move that one, or book another?", so a weak model can't double-book.
- a booking or free-time search with a service but no master gets the service's own master, not
  whoever typed the request (the executor's fallback) - so the card shows who'll really do it.
- a booking with no service, no master and no found slot while the model itself is still asking
  something ("which service?") - confirming it would put an empty visit on whoever typed the request.
- record numbers the model quoted back ("(ID 747)", "client_id=12") are taken out of the text.
- a plan with nothing to do whose summary is a question: the summary goes into questions too.

Reads only, through the same permission helpers as the API.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.ai.plan import MAX_QUESTIONS, AssistantPlan, CreateClient
from app.api.core.permissions import (
    check_client_access,
    check_service_access,
    check_specialist_in_scope,
    check_visit_access,
)
from app.db.models.service import Service
from app.db.models.user import User
from app.db.models.visit import Visit

# a visit that started a little while ago is the client in the chair, not a typo
PAST_GRACE = timedelta(minutes=30)
WHEN_FIELDS = ("start", "not_before")
BOOKINGS = ("create_visit", "reschedule_visit")
SUMMARY_MAX = 500
QUESTION_MAX = 300

_TEXT = {
    # a made-up id and one from another salon read the same - nothing says the record exists elsewhere
    "foreign": {
        "note": {
            "en": "I couldn't find some of the records in the request, so that step is not in the plan.",
            "ru": "Часть записей из запроса не нашлась, поэтому этого шага нет в плане.",
            "cs": "Některé záznamy z požadavku se nenašly, proto tento krok v plánu není.",
            "pl": "Część rekordów z prośby nie została znaleziona, dlatego tego kroku nie ma w planie.",
            "de": "Einige Einträge aus der Anfrage wurden nicht gefunden, deshalb fehlt dieser Schritt im Plan.",
        },
        "question": {
            "en": "Which client or visit did you mean? A name and date help me find it.",
            "ru": "Уточните, какого клиента или какой визит вы имели в виду? Подойдут имя и дата.",
            "cs": "Upřesněte, kterého klienta nebo kterou návštěvu jste měli na mysli? Stačí jméno a datum.",
            "pl": "Doprecyzuj, o którego klienta lub którą wizytę chodzi. Wystarczy imię i data.",
            "de": "Welchen Kunden oder welchen Besuch meinen Sie? Name und Datum genügen.",
        },
    },
    "past": {
        "note": {
            "en": "The requested time has already passed, so the booking is not in the plan.",
            "ru": "Указанное время уже прошло, поэтому записи нет в плане.",
            "cs": "Požadovaný čas už uplynul, proto rezervace v plánu není.",
            "pl": "Podany czas już minął, dlatego rezerwacji nie ma w planie.",
            "de": "Die angegebene Zeit ist bereits vorbei, deshalb fehlt die Buchung im Plan.",
        },
        "question": {
            "en": "That time has already passed. Which day and time should I use instead?",
            "ru": "Это время уже прошло. На какой день и время записать?",
            "cs": "Tento čas už uplynul. Na jaký den a čas to mám zapsat?",
            "pl": "Ten czas już minął. Na jaki dzień i godzinę mam wpisać rezerwację?",
            "de": "Diese Zeit ist bereits vorbei. Für welchen Tag und welche Uhrzeit soll ich die Buchung eintragen?",
        },
    },
    "no_client": {
        "note": {
            "en": "That client isn't in your list, so the step is not in the plan.",
            "ru": "Такого клиента в вашей базе нет, поэтому этого шага нет в плане.",
            "cs": "Takový klient ve vašem seznamu není, proto tento krok v plánu není.",
            "pl": "Takiego klienta nie ma na Twojej liście, dlatego tego kroku nie ma w planie.",
            "de": "Diesen Kunden gibt es in Ihrer Liste nicht, deshalb fehlt dieser Schritt im Plan.",
        },
        "question": {
            "en": "No client called \u201c{who}\u201d was found. Could you check the name or give a phone "
                  "number - or should a new client be added?",
            "ru": "Клиента \u00ab{who}\u00bb не нашлось. Уточните имя или телефон - или добавить нового клиента?",
            "cs": "Klient \u201e{who}\u201c se nenašel. Upřesněte jméno nebo telefon - nebo mám přidat nového klienta?",
            "pl": "Nie znaleziono klienta \u201e{who}\u201d. Doprecyzuj imię lub telefon - albo mam dodać nowego klienta?",
            "de": "Ein Kunde \u201e{who}\u201c wurde nicht gefunden. Präzisieren Sie Namen oder Telefonnummer - oder soll ich einen neuen Kunden anlegen?",
        },
    },
    "new_card": {
        "note": {
            "en": "\u201c{who}\u201d isn't in your list, so a new card will be created.",
            "ru": "Клиента \u00ab{who}\u00bb в базе нет - будет создана новая карточка.",
            "cs": "Klient \u201e{who}\u201c v seznamu není - vytvoří se nová karta.",
            "pl": "Klienta \u201e{who}\u201d nie ma na liście - powstanie nowa karta.",
            "de": "\u201e{who}\u201c steht nicht in der Liste - es wird eine neue Karte angelegt.",
        },
    },
    "many_clients": {
        "note": {
            "en": "Several clients fit the name, so the step is not in the plan yet.",
            "ru": "Под это имя подходят несколько клиентов, поэтому шага пока нет в плане.",
            "cs": "Jménu odpovídá víc klientů, proto krok zatím v plánu není.",
            "pl": "Do tego imienia pasuje kilku klientów, dlatego tego kroku jeszcze nie ma w planie.",
            "de": "Der Name passt zu mehreren Kunden, deshalb fehlt dieser Schritt noch im Plan.",
        },
        "question": {
            "en": "Several clients match \u201c{who}\u201d: {names}. Which one did you mean?",
            "ru": "Под \u00ab{who}\u00bb подходят несколько клиентов: {names}. Кого именно вы имели в виду?",
            "cs": "Na \u201e{who}\u201c sedí víc klientů: {names}. Kterého jste měli na mysli?",
            "pl": "Do \u201e{who}\u201d pasuje kilku klientów: {names}. O którego chodzi?",
            "de": "Zu \u201e{who}\u201c passen mehrere Kunden: {names}. Welchen meinen Sie?",
        },
    },
    "busy": {
        "note": {
            "en": "The master already has a booking at that time, so it is not in the plan.",
            "ru": "У мастера на это время уже есть запись, поэтому её нет в плане.",
            "cs": "Pracovník má na tento čas už jinou rezervaci, proto v plánu není.",
            "pl": "Specjalista ma w tym czasie już inną rezerwację, dlatego jej nie ma w planie.",
            "de": "Der Mitarbeiter hat zu dieser Zeit bereits eine andere Buchung, deshalb fehlt sie im Plan.",
        },
        "question": {
            "en": "{who} is already booked on {day} at {time}.{free} Which time should I use?",
            "ru": "{who} {day} в {time} уже занят(а).{free} На какое время записать?",
            "cs": "{who} je {day} v {time} už obsazen(a).{free} Na jaký čas to mám dát?",
            "pl": "Termin u {who} w dniu {day} o {time} jest już zajęty.{free} Na jaką godzinę mam wpisać rezerwację?",
            "de": "{who} ist am {day} um {time} bereits belegt.{free} Für welche Uhrzeit soll ich die Buchung eintragen?",
        },
        "free": {
            "en": " Free: {times}.",
            "ru": " Свободно: {times}.",
            "cs": " Volno: {times}.",
            "pl": " Wolne: {times}.",
            "de": " Frei: {times}.",
        },
    },
    "move_not_new": {
        "note": {
            "en": "You asked to move a visit, but the plan made a new booking, so it is not in the plan.",
            "ru": "Вы просили перенести визит, а в плане была новая запись, поэтому её нет в плане.",
            "cs": "Chtěli jste návštěvu přesunout, ale plán zapisoval novou, proto v plánu není.",
            "pl": "Prośba dotyczyła przeniesienia wizyty, a w planie była nowa rezerwacja, dlatego jej nie ma w planie.",
            "de": "Es sollte ein Besuch verschoben werden, der Plan enthielt aber eine neue Buchung, deshalb fehlt sie im Plan.",
        },
        "question": {
            "en": "{who} already has {what}. Should I move that visit, or book one more?",
            "ru": "У клиента {who} уже есть запись: {what}. Перенести её или записать ещё одну?",
            "cs": "{who} už má rezervaci: {what}. Mám ji přesunout, nebo zapsat další?",
            "pl": "{who} ma już rezerwację: {what}. Przenieść ją, czy dodać kolejną?",
            "de": "{who} hat bereits eine Buchung: {what}. Soll ich sie verschieben oder eine weitere eintragen?",
        },
    },
    "no_service": {
        "note": {
            "en": "The service isn't clear yet, so the booking is not in the plan.",
            "ru": "Услуга пока не ясна, поэтому записи нет в плане.",
            "cs": "Služba zatím není jasná, proto rezervace v plánu není.",
            "pl": "Usługa nie jest jeszcze jasna, dlatego rezerwacji nie ma w planie.",
            "de": "Die Leistung ist noch unklar, deshalb fehlt die Buchung im Plan.",
        },
        "question": {
            "en": "Which service should I book, and with which master?",
            "ru": "На какую услугу и к какому мастеру записать?",
            "cs": "Na jakou službu a ke kterému pracovníkovi to mám zapsat?",
            "pl": "Na jaką usługę i do którego specjalisty mam wpisać rezerwację?",
            "de": "Für welche Leistung und bei welchem Mitarbeiter soll ich die Buchung eintragen?",
        },
    },
    "dup_client": {
        "note": {
            "en": "A client with that name is already in your list, so no new card is in the plan yet.",
            "ru": "Клиент с таким именем уже есть в базе, поэтому новой карточки пока нет в плане.",
            "cs": "Klient s tímto jménem už v seznamu je, proto nová karta zatím v plánu není.",
            "pl": "Klient o takim imieniu jest już na liście, dlatego nowej karty jeszcze nie ma w planie.",
            "de": "Ein Kunde mit diesem Namen ist bereits in der Liste, deshalb fehlt die neue Karte noch im Plan.",
        },
        "question": {
            "en": "You already have {names}. Is it them, or another person? For a new card, add a phone number.",
            "ru": "В базе уже есть {names}. Это она/он, или другой человек? Для новой карточки укажите телефон.",
            "cs": "V seznamu už je {names}. Je to on/ona, nebo jiný člověk? Pro novou kartu přidejte telefon.",
            "pl": "Na liście jest już {names}. Czy to ta sama osoba, czy ktoś inny? Aby utworzyć nową kartę, dodaj numer telefonu.",
            "de": "In der Liste ist bereits {names}. Ist es dieselbe Person oder jemand anderes? Für eine neue Karte fügen Sie eine Telefonnummer hinzu.",
        },
    },
}
MAX_NAMES = 5
FREE_TIMES = 3
# the person said it's somebody new ("новая клиентка", "new client", "nová klientka", "другой человек")
_SAYS_NEW = re.compile(r"\b(?:нов\w*|друг(?:ой|ая|ую|ого)|new|another|different|nov[aáéouý]\w*|jin[aáéýou]\w*)\b",
                       re.I)

# "move/reschedule" in the three languages; a new booking under such a request is most likely a botched move
_SAYS_MOVE = re.compile(r"(?:перен[её]с|перенос|передвин|сдвин|přesu[nň]|přeplán|posu[nň]|\bmove|\bmoving|"
                        r"reschedul|\bshift)", re.I)

# models sometimes quote our record numbers back ("Olga Belova (ID 747)"); a person never needs them
_ID_IN_BRACKETS = re.compile(r"\s*\(\s*id\s*[:#=]?\s*\d+\s*\)", re.I)
_ID_WORD = re.compile(r"\s*\bid\s*[:#=]?\s*\d+\b", re.I)
_ID_FIELD = re.compile(r"\b([a-z]+)_id\s*[:=]?\s*\d+", re.I)


def _plain(text: str) -> str:
    text = _ID_FIELD.sub(r"\1", _ID_WORD.sub("", _ID_IN_BRACKETS.sub("", text)))
    return re.sub(r"\s+([.,;:!?])", r"\1", re.sub(r"[ \t]{2,}", " ", text)).strip()


def _finish(plan: AssistantPlan, update: dict) -> AssistantPlan:
    update["summary"] = _plain(update.get("summary", plan.summary))
    update["questions"] = [q for q in (_plain(q) for q in update.get("questions", plan.questions)) if q]
    # through JSON again, so the refs and every other rule of the plan are checked once more
    return AssistantPlan.model_validate_json(plan.model_copy(update=update).model_dump_json())


def _say(kind: str, part: str, locale: str, **values) -> str:
    texts = _TEXT[kind][part]
    return texts.get(locale, texts["en"]).format(**values)


def _busy(db: Session, user: User, action, start: datetime, zone: ZoneInfo, locale: str) -> Optional[dict]:
    """The master is taken at a booking's time: what to tell the person, else None.
    Same overlap check as saving the visit, and free times from the same search as find_free_slot."""
    from app.ai.executor import DEFAULT_MINUTES
    from app.api.core.slot_search import find_staff_slot
    from app.api.crud.crud_visit import find_overlapping_visit

    begin = start.astimezone(timezone.utc).replace(tzinfo=None)
    service = None
    if action.action == "create_visit":
        specialist_id = action.specialist_id or user.id
        if action.service_id:
            service = db.get(Service, action.service_id)
        minutes = action.duration_minutes or (service.duration_minutes if service and service.duration_minutes
                                              else DEFAULT_MINUTES)
        exclude = None
    else:
        visit = db.get(Visit, action.visit_id)
        if visit is None:
            return None
        specialist_id = visit.specialist_id
        minutes = int(((visit.date_end - visit.date_start).total_seconds() if visit.date_end else DEFAULT_MINUTES * 60) // 60)
        exclude = visit.id
    if not find_overlapping_visit(db, specialist_id, begin, begin + timedelta(minutes=minutes), exclude):
        return None
    times, after = [], begin
    for _ in range(FREE_TIMES):
        found = find_staff_slot(db, specialist_id, service=service, duration_minutes=minutes, start_from=after,
                                days_ahead=7, timezone_name=str(zone))
        if not found:
            break
        times.append(found)
        after = found + timedelta(minutes=minutes)
    master = db.get(User, specialist_id)
    when = _local(begin, zone)
    # free times on the same day read as just the hour, other days get the date too
    labels = [t.strftime("%H:%M") if t.date() == when.date() else t.strftime("%d.%m %H:%M")
              for t in (_local(x, zone) for x in times)]
    free = _say("busy", "free", locale, times=", ".join(labels)) if labels else ""
    return {"who": master.full_name if master and master.full_name else "?",
            "day": when.strftime("%d.%m"), "time": when.strftime("%H:%M"), "free": free}


def _local(value: datetime, zone: ZoneInfo) -> datetime:
    return value.replace(tzinfo=timezone.utc).astimezone(zone)


def _duplicate(db: Session, user: User, action, text: str) -> Optional[dict]:
    """A new card for somebody who looks like a client already in the salon: names to ask about."""
    from app.ai.client_search import own_clients, similar_names
    from app.db.models.client import Client

    alike = similar_names(action.full_name, own_clients(db, user))
    if not alike:
        return None
    from app.api.core import client_contacts

    phone, email = action.contact_phone or "", (action.contact_email or "").lower()
    same_contact = bool((phone or email) and client_contacts.find_clients(
        db, db.query(Client).filter(Client.id.in_([cid for cid, _ in alike])), phone=phone or None,
        email=email or None))
    if not same_contact and (phone or email or _SAYS_NEW.search(text or "")):
        # a contact of their own, or the person said it's someone new: a namesake, not a duplicate
        return None
    names = ", ".join(name for _, name in alike[:MAX_NAMES]) + ("..." if len(alike) > MAX_NAMES else "")
    return {"names": names}


def _existing_visit(db: Session, user: User, client_id: int, now_utc: datetime, zone: ZoneInfo,
                    locale: str) -> Optional[dict]:
    """The client's next live visit the person can see, said the way they'd say it."""
    from app.api.core.permissions import check_visit_access
    from app.db.models.client import Client

    rows = db.query(Visit).filter(Visit.client_id == client_id, Visit.deleted_at.is_(None),
                                  Visit.status.in_(("planned", "in_progress")),
                                  Visit.date_start >= now_utc.replace(tzinfo=None) - PAST_GRACE
                                  ).order_by(Visit.date_start, Visit.id).limit(5).all()
    visit = next((v for v in rows if check_visit_access(db, user, v)), None)
    if visit is None:
        return None
    when = _local(visit.date_start, zone)
    joint = {"en": " at ", "ru": " в ", "cs": " v ", "pl": " o ", "de": " um "}.get(locale, " at ")
    what = f"{visit.service_name or '?'}, {when.strftime('%d.%m')}{joint}{when.strftime('%H:%M')}"
    client = db.get(Client, client_id)
    return {"who": (client.full_name if client and client.full_name else "?")[:60], "what": what[:120]}


def _service_master(db: Session, scope, action) -> Optional[int]:
    """The master of the action's service, when the model named a service but no master."""
    if action.action not in ("create_visit", "find_free_slot") or getattr(action, "specialist_id", None):
        return None
    if getattr(action, "slot_ref", None) or not getattr(action, "service_id", None):
        return None  # a found slot already carries its master
    if not scope.ok("service_id", action.service_id):
        return None
    service = db.get(Service, action.service_id)
    master = service.specialist_id if service else None
    return master if master and scope.ok("specialist_id", master) else None


def _lookup(db: Session, user: User, action) -> tuple[Optional[str], dict]:
    """A find_client the executor would not resolve to exactly one client: why, and what to say."""
    from app.ai.client_search import find_clients

    who = (action.name or action.phone or action.email or "").strip()
    rows = find_clients(db, user, name=action.name, phone=action.phone, email=action.email)
    who = who.replace("\u00ab", "").replace("\u00bb", "").replace('"', "")[:60]
    if not rows:
        return "no_client", {"who": who}
    if len(rows) > 1:
        names = ", ".join(name for _, name in rows[:MAX_NAMES]) + ("..." if len(rows) > MAX_NAMES else "")
        return "many_clients", {"who": who, "names": names}
    return None, {}


def _new_card(action, plan: AssistantPlan) -> Optional[CreateClient]:
    """A booking for a name nobody in the salon has: a new card in place of the search (XT-1226).
    Only for bookings - moving, cancelling or writing needs a client who is already there."""
    if not action.name or not action.ref:
        return None
    if not any(a.action == "create_visit" and a.client_ref == action.ref for a in plan.actions):
        return None
    return CreateClient(action="create_client", ref=action.ref, full_name=action.name,
                        contact_phone=action.phone, contact_email=action.email)


def _salon_offsets(zone: ZoneInfo, year: int) -> set:
    return {datetime(year, month, 15, 12, tzinfo=zone).utcoffset() for month in (1, 7)}


def fix_offset(value: Optional[datetime], zone: ZoneInfo) -> Optional[datetime]:
    """Same wall clock with the salon's offset for that date, when the model used the salon's
    other (summer/winter) offset. Anything else is left alone."""
    if value is None or value.utcoffset() is None:
        return value
    wall = value.replace(tzinfo=None)
    right = wall.replace(tzinfo=zone)
    if value.utcoffset() == right.utcoffset():
        return value
    if value.utcoffset() not in _salon_offsets(zone, wall.year):
        return value
    return right.astimezone(timezone(right.utcoffset()))


class _Scope:
    """Cached yes/no per id: can this user act on it?"""

    def __init__(self, db: Session, user: User):
        self.db, self.user = db, user
        self.seen: dict[tuple, bool] = {}

    def ok(self, field: str, value: int) -> bool:
        key = (field, value)
        if key not in self.seen:
            self.seen[key] = self._check(field, value)
        return self.seen[key]

    def _check(self, field: str, value: int) -> bool:
        db, user = self.db, self.user
        if field == "client_id":
            return check_client_access(db, user, value)
        if field == "specialist_id":
            return check_specialist_in_scope(db, user, value)
        if field == "service_id":
            service = db.query(Service).filter(Service.id == value, Service.deleted_at.is_(None)).first()
            return bool(service) and check_service_access(db, user, service)
        if field == "visit_id":
            visit = db.query(Visit).filter(Visit.id == value, Visit.deleted_at.is_(None)).first()
            return bool(visit) and check_visit_access(db, user, visit)
        return True


ID_FIELDS = ("client_id", "specialist_id", "service_id", "visit_id")


def review_plan(db: Session, user: User, plan: AssistantPlan, *, locale: str, tz: str,
                now: Optional[datetime] = None, text: str = "") -> AssistantPlan:
    """now: naive UTC, like everywhere else in the assistant."""
    try:
        zone = ZoneInfo(tz)
    except Exception:
        zone = ZoneInfo("UTC")
    now_utc = (now or datetime.now(timezone.utc).replace(tzinfo=None)).replace(tzinfo=timezone.utc)
    scope = _Scope(db, user)
    kept, dropped_refs, why = [], set(), []
    asked = []  # (kind, values) for find_client questions, they name who was looked for
    moves = any(a.action in ("reschedule_visit", "cancel_visit") for a in plan.actions)
    says_move = bool(_SAYS_MOVE.search(text or ""))
    new_cards = {}  # ref -> name, cards we put in place of a search that found nobody

    for action in plan.actions:
        problem = None
        master = _service_master(db, scope, action)
        if master is not None:
            action = action.model_copy(update={"specialist_id": master})
        for field in ID_FIELDS:
            value = getattr(action, field, None)
            if value is not None and not scope.ok(field, value):
                problem = "foreign"
        for field in ("client_ref", "slot_ref"):
            if getattr(action, field, None) in dropped_refs:
                problem = problem or "foreign"
        fixed = {f: fix_offset(getattr(action, f), zone) for f in WHEN_FIELDS
                 if getattr(action, f, None) is not None}
        start = fixed.get("start")
        if problem is None and action.action in BOOKINGS and start is not None \
                and start < now_utc - PAST_GRACE:
            problem = "past"
        if problem is None and action.action in BOOKINGS and start is not None:
            taken = _busy(db, user, action, start, zone, locale)
            if taken:
                problem = "busy"
                asked.append(("busy", taken))
        if problem is None and plan.questions and action.action == "create_visit" and not action.service_id \
                and not action.specialist_id and not action.slot_ref:
            problem = "no_service"
        if problem is None and action.action == "create_visit" and says_move and not moves \
                and action.client_id is not None:
            there = _existing_visit(db, user, action.client_id, now_utc, zone, locale)
            if there:
                problem = "move_not_new"
                asked.append(("move_not_new", there))
        if problem is None and action.action == "find_client":
            problem, values = _lookup(db, user, action)
            card = _new_card(action, plan) if problem == "no_client" and not says_move else None
            if card:
                action, problem = card, None
                new_cards[card.ref] = values["who"]
            elif problem:
                asked.append((problem, values))
        if problem is None and action.action == "create_client":
            dup = _duplicate(db, user, action, text)
            if dup:
                problem = "dup_client"
                asked.append(("dup_client", dup))
        if problem:
            if getattr(action, "ref", None):
                dropped_refs.add(action.ref)
            if problem not in why:
                why.append(problem)
            continue
        kept.append(action.model_copy(update=fixed) if fixed else action)

    # the booking fell out (busy, in the past), so nobody asked for the card on its own
    used = {getattr(a, "client_ref", None) for a in kept}
    kept = [a for a in kept if getattr(a, "ref", None) not in new_cards or a.ref in used]
    cards = " ".join(_say("new_card", "note", locale, who=who) for ref, who in new_cards.items() if ref in used)
    if cards:
        plan = plan.model_copy(update={"summary": f"{cards} {plan.summary}".strip()[:SUMMARY_MAX]})

    if not why:
        questions = list(plan.questions)
        # some models ask in the summary and leave questions empty - then the person has nothing to answer
        if not kept and not questions and plan.summary.rstrip().endswith("?"):
            questions = [plan.summary.strip()[:QUESTION_MAX]]
        return _finish(plan, {"actions": kept, "questions": questions})

    questions = list(plan.questions)
    for kind, values in asked:
        # the concrete "who did you mean" goes first, the model's own questions may be about other things
        questions.insert(0, _say(kind, "question", locale, **values)[:QUESTION_MAX])
    for kind in why:
        if kind == "no_service":
            continue  # the model already asks what to book - its question is the one to answer
        if kind not in ("no_client", "many_clients", "busy", "dup_client", "move_not_new") \
                and len(questions) < MAX_QUESTIONS:
            questions.append(_say(kind, "question", locale))
    questions = questions[:MAX_QUESTIONS]
    notes = " ".join(_say(kind, "note", locale) for kind in why)
    writes_left = any(a.action not in ("find_client", "find_free_slot") for a in kept)
    # the model's summary describes the steps we just took out, so it only stays next to steps that remain
    summary = f"{notes} {plan.summary}".strip() if writes_left else notes
    return _finish(plan, {"actions": kept, "questions": questions, "summary": summary[:SUMMARY_MAX]})
