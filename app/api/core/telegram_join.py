"""N1: "I work at salon X" through the service bot, from a chat that has no Xtrix account yet.

The bot asks for a name, the salon and an email, then every platform admin with a linked chat gets the
request with a button per salon whose name matches. Approving it only tells that salon's owner (email and,
if linked, the bot); the owner adds the person in Xtrix and gives the role. The asking chat gets no access:
it links later through the usual one-time link like any account.
"""
import re
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.api.core.notification_outbox import enqueue_notification
from app.api.core.notification_transport import OutboundMessage
from app.api.core.telegram_bot import queue_message
from app.db.models.business import Business
from app.db.models.notification_outbox import NotificationOutbox
from app.db.models.telegram_link import JOIN_OPEN, TelegramJoinRequest, TelegramLink
from app.db.models.user import User
from app.db.models.user_preferences import UserPreferences
from app.api.core.permissions import salon_owner_clause
from app.api.core.i18n import language_code

EMAIL_KIND = "telegram_join_request"
PER_DAY = 3
MATCHES = 5
FIELD_MAX = 120
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_NEXT = {"name": "salon", "salon": "email", "email": "pending"}

_TEXTS = {
    "ask_name": {
        "en": "Request to join a salon on Xtrix. Your first and last name? (/cancel to stop)",
        "ru": "Заявка в салон на Xtrix. Ваши имя и фамилия? (/cancel — отменить)",
        "cs": "Žádost o přidání do salonu na Xtrix. Vaše jméno a příjmení? (/cancel — zrušit)",
        "pl": "Prośba o dołączenie do salonu w Xtrix. Podaj imię i nazwisko. (/cancel — anuluj)",
        "de": "Anfrage zum Beitritt zu einem Salon bei Xtrix. Wie lauten Ihr Vor- und Nachname? (/cancel zum Abbrechen)",
    },
    "ask_salon": {
        "en": "Which salon do you work at? Its name as it is on Xtrix.",
        "ru": "В каком салоне вы работаете? Название, как на Xtrix.",
        "cs": "Ve kterém salonu pracujete? Název, jak je na Xtrix.",
        "pl": "W którym salonie pracujesz? Podaj nazwę taką jak w Xtrix.",
        "de": "In welchem Salon arbeiten Sie? Nennen Sie den Namen so, wie er bei Xtrix steht.",
    },
    "ask_email": {
        "en": "Your email: the salon will invite you to Xtrix with it.",
        "ru": "Ваш email: салон пригласит вас в Xtrix на него.",
        "cs": "Váš e-mail: salon vás na něj pozve do Xtrix.",
        "pl": "Twój adres e-mail: salon zaprosi Cię na niego do Xtrix.",
        "de": "Ihre E-Mail-Adresse: Der Salon lädt Sie damit zu Xtrix ein.",
    },
    "bad_email": {
        "en": "That doesn't look like an email. Please send it again, for example name@example.com.",
        "ru": "Это не похоже на email. Пришлите ещё раз, например name@example.com.",
        "cs": "Tohle nevypadá jako e-mail. Pošlete ho prosím znovu, třeba jmeno@example.com.",
        "pl": "To nie wygląda na adres e-mail. Wyślij go jeszcze raz, na przykład imie@example.com.",
        "de": "Das sieht nicht nach einer E-Mail-Adresse aus. Bitte senden Sie sie erneut, zum Beispiel name@example.com.",
    },
    "sent": {
        "en": "Thank you, the request is sent. Once Xtrix confirms it, the salon owner will add you.",
        "ru": "Спасибо, заявка отправлена. Когда Xtrix её подтвердит, владелец салона добавит вас.",
        "cs": "Děkujeme, žádost je odeslána. Jakmile ji Xtrix potvrdí, majitel salonu vás přidá.",
        "pl": "Dziękujemy, prośba została wysłana. Gdy Xtrix ją potwierdzi, właściciel salonu doda Cię do zespołu.",
        "de": "Vielen Dank, die Anfrage wurde gesendet. Sobald Xtrix sie bestätigt hat, fügt der Inhaber des Salons Sie hinzu.",
    },
    "waiting": {
        "en": "Your request is already with Xtrix. We'll write here when it's decided. (/cancel to withdraw)",
        "ru": "Ваша заявка уже у Xtrix. Напишем сюда, когда решим. (/cancel — отозвать)",
        "cs": "Vaše žádost už je u Xtrix. Napíšeme sem, až bude rozhodnuto. (/cancel — stáhnout)",
        "pl": "Twoja prośba jest już w Xtrix. Napiszemy tutaj, gdy zostanie rozpatrzona. (/cancel — wycofaj)",
        "de": "Ihre Anfrage liegt bereits bei Xtrix. Wir schreiben Ihnen hier, sobald entschieden ist. (/cancel zum Zurückziehen)",
    },
    "too_many": {
        "en": "Too many requests from this chat today. Please try again tomorrow.",
        "ru": "Слишком много заявок из этого чата за сегодня. Попробуйте завтра.",
        "cs": "Z tohoto chatu je dnes příliš mnoho žádostí. Zkuste to prosím zítra.",
        "pl": "Dzisiaj z tego czatu wysłano zbyt wiele próśb. Spróbuj ponownie jutro.",
        "de": "Aus diesem Chat gab es heute zu viele Anfragen. Bitte versuchen Sie es morgen erneut.",
    },
    "cancelled": {
        "en": "The request is cancelled.",
        "ru": "Заявка отменена.",
        "cs": "Žádost je zrušena.",
        "pl": "Prośba została anulowana.",
        "de": "Die Anfrage wurde abgebrochen.",
    },
    "approved": {
        "en": "Xtrix confirmed your request and told the owner of {salon}. They will add you; the invitation comes "
              "to your email.",
        "ru": "Xtrix подтвердил заявку и сообщил владельцу салона {salon}. Он добавит вас, приглашение придёт на "
              "вашу почту.",
        "cs": "Xtrix žádost potvrdil a dal vědět majiteli salonu {salon}. Přidá vás, pozvánka přijde na váš e-mail.",
        "pl": "Xtrix potwierdził Twoją prośbę i poinformował właściciela salonu {salon}. Doda on Cię do zespołu, a zaproszenie przyjdzie na Twój adres e-mail.",
        "de": "Xtrix hat Ihre Anfrage bestätigt und den Inhaber von {salon} informiert. Er fügt Sie hinzu, die Einladung kommt per E-Mail.",
    },
    "declined": {
        "en": "Xtrix could not confirm your request. Please contact the salon directly.",
        "ru": "Xtrix не смог подтвердить вашу заявку. Свяжитесь с салоном напрямую.",
        "cs": "Xtrix vaši žádost nemohl potvrdit. Obraťte se prosím přímo na salon.",
        "pl": "Xtrix nie mógł potwierdzić Twojej prośby. Skontaktuj się bezpośrednio z salonem.",
        "de": "Xtrix konnte Ihre Anfrage nicht bestätigen. Bitte wenden Sie sich direkt an den Salon.",
    },
    "admin_request": {
        "en": "Join request #{id}: {name}, {email}{username}.\nSalon in the request: {salon}\n{matches}",
        "ru": "Заявка в салон #{id}: {name}, {email}{username}.\nСалон в заявке: {salon}\n{matches}",
        "cs": "Žádost do salonu #{id}: {name}, {email}{username}.\nSalon v žádosti: {salon}\n{matches}",
        "pl": "Prośba o dołączenie do salonu #{id}: {name}, {email}{username}.\nSalon w prośbie: {salon}\n{matches}",
        "de": "Beitrittsanfrage #{id}: {name}, {email}{username}.\nSalon in der Anfrage: {salon}\n{matches}",
    },
    "admin_found": {
        "en": "Pick the salon to confirm, or decline.",
        "ru": "Выберите салон, чтобы подтвердить, или отклоните.",
        "cs": "Vyberte salon k potvrzení, nebo zamítněte.",
        "pl": "Wybierz salon, aby potwierdzić, lub odrzuć prośbę.",
        "de": "Wählen Sie den Salon zur Bestätigung oder lehnen Sie die Anfrage ab.",
    },
    "admin_none": {
        "en": "No salon by that name on Xtrix.",
        "ru": "Салона с таким названием в Xtrix нет.",
        "cs": "Salon s tímto názvem na Xtrix není.",
        "pl": "W Xtrix nie ma salonu o takiej nazwie.",
        "de": "Einen Salon mit diesem Namen gibt es bei Xtrix nicht.",
    },
    "button_decline": {"en": "✗ Decline", "ru": "✗ Отклонить", "cs": "✗ Zamítnout",
                      "pl": "✗ Odrzuć", "de": "✗ Ablehnen"},
    "done_approved": {"en": "Sent to the owner of {salon}.", "ru": "Отправлено владельцу {salon}.",
                      "cs": "Odesláno majiteli {salon}.",
                      "pl": "Wysłano do właściciela {salon}.", "de": "An den Inhaber von {salon} gesendet."},
    "done_declined": {"en": "Declined.", "ru": "Отклонено.", "cs": "Zamítnuto.",
                      "pl": "Odrzucono.", "de": "Abgelehnt."},
    "done_already": {"en": "Already handled.", "ru": "Уже решено.", "cs": "Už vyřízeno.",
                    "pl": "Już załatwione.", "de": "Bereits bearbeitet."},
    "done_no_salon": {"en": "That salon is gone.", "ru": "Этого салона больше нет.", "cs": "Tento salon už není.",
                      "pl": "Tego salonu już nie ma.", "de": "Diesen Salon gibt es nicht mehr."},
    "owner_bot": {
        "en": "{name} ({email}) says they work at {salon}, and Xtrix confirmed it. To give access, add them in "
              "Xtrix: Employees.",
        "ru": "{name} ({email}) говорит, что работает в {salon}, Xtrix это подтвердил. Чтобы дать доступ, добавьте "
              "сотрудника в Xtrix: Сотрудники.",
        "cs": "{name} ({email}) uvádí, že pracuje v {salon}, a Xtrix to potvrdil. Pro přístup ho přidejte v Xtrix: "
              "Zaměstnanci.",
        "pl": "{name} ({email}) twierdzi, że pracuje w {salon}, a Xtrix to potwierdził. Aby przyznać dostęp, dodaj tę osobę w Xtrix: Pracownicy.",
        "de": "{name} ({email}) gibt an, bei {salon} zu arbeiten, und Xtrix hat dies bestätigt. Um Zugang zu gewähren, fügen Sie die Person in Xtrix unter Mitarbeiter hinzu.",
    },
}

# owner emails use the staff UI language codes
_EMAIL_TEXTS = {
    "en": ("{name} asks to join {salon} on Xtrix",
           "Hello,\n\n{name} ({email}) wrote to the Xtrix bot that they work at {salon}, and Xtrix confirmed the "
           "request.\n\nNothing has changed in your salon yet. If it's right, add them in Employees and pick their "
           "role: {link}\nIf you don't know this person, just ignore this email.\n\nThe Xtrix team"),
    "ru": ("{name} просится в {salon} на Xtrix",
           "Здравствуйте!\n\n{name} ({email}) написал(а) боту Xtrix, что работает в {salon}, и Xtrix подтвердил "
           "заявку.\n\nВ салоне пока ничего не изменилось. Если всё верно, добавьте сотрудника в разделе «Сотрудники» "
           "и выберите роль: {link}\nЕсли вы не знаете этого человека, просто не отвечайте на письмо.\n\nКоманда Xtrix"),
    "cs": ("{name} žádá o přidání do {salon} na Xtrix",
           "Dobrý den,\n\n{name} ({email}) napsal(a) botovi Xtrix, že pracuje v {salon}, a Xtrix žádost potvrdil.\n\n"
           "Ve vašem salonu se zatím nic nezměnilo. Pokud to sedí, přidejte ho v sekci Zaměstnanci a vyberte roli: "
           "{link}\nPokud tohoto člověka neznáte, e-mail ignorujte.\n\nTým Xtrix"),
    "pl": ("{name} prosi o dołączenie do {salon} w Xtrix",
           "Dzień dobry,\n\n{name} ({email}) napisał(a) do bota Xtrix, że pracuje w {salon}, a Xtrix potwierdził "
           "prośbę.\n\nW Państwa salonie nic się jeszcze nie zmieniło. Jeśli wszystko się zgadza, proszę dodać tę osobę w sekcji "
           "Pracownicy i wybrać jej rolę: {link}\nJeśli nie znają Państwo tej osoby, prosimy zignorować tę wiadomość.\n\nZespół Xtrix"),
    "de": ("{name} möchte {salon} bei Xtrix beitreten",
           "Guten Tag,\n\n{name} ({email}) hat dem Xtrix-Bot geschrieben, bei {salon} zu arbeiten, und Xtrix hat die "
           "Anfrage bestätigt.\n\nIn Ihrem Salon hat sich noch nichts geändert. Wenn es stimmt, fügen Sie die Person unter Mitarbeiter hinzu "
           "und wählen Sie ihre Rolle: {link}\nFalls Sie diese Person nicht kennen, ignorieren Sie diese E-Mail einfach.\n\nDas Xtrix-Team"),
}


def _t(key: str, language: str, **values: Any) -> str:
    text = _TEXTS[key].get(language) or _TEXTS[key]["en"]
    return text.format(**values) if values else text


def _clean(text: str) -> str:
    return " ".join(text.split())[:FIELD_MAX]


def _open_request(db: Session, chat_id: int) -> Optional[TelegramJoinRequest]:
    return (db.query(TelegramJoinRequest)
            .filter(TelegramJoinRequest.chat_id == chat_id, TelegramJoinRequest.status.in_(JOIN_OPEN))
            .with_for_update().first())


def on_stranger_message(db: Session, chat_id: int, sender: dict, language: str, text: str, key: str) -> bool:
    """Handle a message from a chat with no account; False means it isn't about a join request."""
    command = text.strip().split(" ", 1)[0]
    request = _open_request(db, chat_id)
    if command == "/join":
        if request is not None:
            reply = "waiting" if request.status == "pending" else f"ask_{request.status}"
            queue_message(db, chat_id, _t(reply, language), key=key, language=language)
            return True
        since = utcnow() - timedelta(days=1)
        recent = (db.query(TelegramJoinRequest)
                  .filter(TelegramJoinRequest.chat_id == chat_id, TelegramJoinRequest.created_at > since).count())
        if recent >= PER_DAY:
            # a stranger can't keep paging the admins
            queue_message(db, chat_id, _t("too_many", language), key=key, language=language)
            return True
        username = sender.get("username")
        db.add(TelegramJoinRequest(chat_id=chat_id, status="name", language=language,
                                   username=username[:64] if isinstance(username, str) else None))
        queue_message(db, chat_id, _t("ask_name", language), key=key, language=language)
        return True
    if request is None:
        return False
    if command == "/cancel":
        request.status = "cancelled"
        queue_message(db, chat_id, _t("cancelled", language), key=key, language=language)
        return True
    if command.startswith("/"):
        return False
    if request.status == "pending":
        queue_message(db, chat_id, _t("waiting", language), key=key, language=language)
        return True
    answer = _clean(text)
    if not answer:
        queue_message(db, chat_id, _t(f"ask_{request.status}", language), key=key, language=language)
        return True
    if request.status == "name":
        request.full_name = answer
    elif request.status == "salon":
        request.salon_name = answer
    else:
        email = text.strip().lower()
        if len(email) > 254 or not _EMAIL.match(email):
            queue_message(db, chat_id, _t("bad_email", language), key=key, language=language)
            return True
        request.email = email
    request.status = _NEXT[request.status]
    if request.status == "pending":
        db.flush()
        queue_message(db, chat_id, _t("sent", language), key=key, language=language)
        _alert_admins(db, request)
    else:
        queue_message(db, chat_id, _t(f"ask_{request.status}", language), key=key, language=language)
    return True


def _matching_salons(db: Session, name: str) -> list[Business]:
    pattern = "%" + name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return (db.query(Business)
            .filter(Business.deleted_at.is_(None), Business.name.ilike(pattern, escape="\\"))
            .order_by(Business.id).limit(MATCHES).all())


def _alert_admins(db: Session, request: TelegramJoinRequest) -> None:
    salons = _matching_salons(db, request.salon_name or "")
    admins = (db.query(TelegramLink).join(User, User.id == TelegramLink.user_id)
              .filter(User.role == "admin", User.deleted_at.is_(None)).all())
    for admin in admins:
        language = language_code(admin.language)
        text = _t("admin_request", language, id=request.id, name=request.full_name, email=request.email,
                  username=f", @{request.username}" if request.username else "", salon=request.salon_name,
                  matches=_t("admin_found" if salons else "admin_none", language))
        buttons = [[{"text": f"✓ {salon.name} #{salon.id}"[:60], "data": f"join:ok:{request.id}:{salon.id}"}]
                   for salon in salons]
        buttons.append([{"text": _t("button_decline", language), "data": f"join:no:{request.id}"}])
        enqueue_notification(db, event_key=f"tg:join:{request.id}:{admin.user_id}", kind="telegram_service",
                             channel="telegram", recipient=str(admin.chat_id), user_id=admin.user_id,
                             language=language, payload={"text": text, "buttons": buttons})


def _parse(data: Any) -> Optional[tuple[str, int, Optional[int]]]:
    if not isinstance(data, str) or len(data) > 64:
        return None
    parts = data.split(":")
    try:
        if len(parts) == 4 and parts[:2] == ["join", "ok"]:
            return "ok", int(parts[2]), int(parts[3])
        if len(parts) == 3 and parts[:2] == ["join", "no"]:
            return "no", int(parts[2]), None
    except ValueError:
        return None
    return None


def on_button(db: Session, callback: dict) -> Optional[dict]:
    """A press on an admin's button. Returns the webhook answer that stops the button spinning."""
    if not isinstance(callback.get("id"), str):
        return None
    answer: dict = {"method": "answerCallbackQuery", "callback_query_id": callback["id"]}
    sender = callback.get("from") if isinstance(callback.get("from"), dict) else {}
    parsed = _parse(callback.get("data"))
    if parsed is None or not isinstance(sender.get("id"), int):
        return answer
    # in a private chat the chat id is the person's id; the role comes from the account on every press
    admin = (db.query(User).join(TelegramLink, TelegramLink.user_id == User.id)
             .filter(TelegramLink.chat_id == sender["id"], User.role == "admin", User.deleted_at.is_(None)).first())
    if admin is None:
        return answer
    link = db.query(TelegramLink).filter(TelegramLink.user_id == admin.id).one()
    language = language_code(link.language)
    action, request_id, business_id = parsed
    request = (db.query(TelegramJoinRequest).filter(TelegramJoinRequest.id == request_id)
               .with_for_update().first())
    if request is None or request.status != "pending":
        return {**answer, "text": _t("done_already", language)}
    asker = language_code(request.language)
    if action == "no":
        _decide(request, "declined", admin, None)
        queue_message(db, request.chat_id, _t("declined", asker), key=f"join:{request.id}:declined", language=asker)
        return {**answer, "text": _t("done_declined", language)}
    salon = db.get(Business, business_id)
    if salon is None or salon.deleted_at is not None:
        return {**answer, "text": _t("done_no_salon", language)}
    _decide(request, "approved", admin, salon.id)
    _tell_owners(db, request, salon)
    queue_message(db, request.chat_id, _t("approved", asker, salon=salon.name), key=f"join:{request.id}:approved",
                  language=asker)
    return {**answer, "text": _t("done_approved", language, salon=salon.name)[:200]}


def _decide(request: TelegramJoinRequest, status: str, admin: User, business_id: Optional[int]) -> None:
    request.status = status
    request.business_id = business_id
    request.decided_by_user_id = admin.id
    request.decided_at = utcnow()


def _tell_owners(db: Session, request: TelegramJoinRequest, salon: Business) -> None:
    owners = (db.query(User).filter(salon_owner_clause(salon.id), User.role == "business_owner",
                                    User.deleted_at.is_(None)).all())
    payload = {"full_name": request.full_name, "email": request.email, "salon": salon.name}
    for owner in owners:
        if owner.email:
            prefs = db.query(UserPreferences).filter(UserPreferences.user_id == owner.id).first()
            language = prefs.language if prefs is not None and prefs.language in _EMAIL_TEXTS else None
            enqueue_notification(db, event_key=f"join:{request.id}:owner:{owner.id}", kind=EMAIL_KIND,
                                 recipient=owner.email, business_id=salon.id, user_id=owner.id, language=language,
                                 payload=payload)
        link = db.query(TelegramLink).filter(TelegramLink.user_id == owner.id).first()
        if link is not None:
            language = language_code(link.language)
            queue_message(db, link.chat_id, _t("owner_bot", language, name=request.full_name, email=request.email,
                                                salon=salon.name),
                          key=f"join:{request.id}:owner:{owner.id}", user_id=owner.id, language=language)


def render_owner_email(row: NotificationOutbox) -> OutboundMessage:
    payload = row.payload or {}
    language = row.language if row.language in _EMAIL_TEXTS else "en"
    base = (settings.frontend_url or "").strip().rstrip("/")
    values = {"name": payload.get("full_name") or "", "email": payload.get("email") or "",
              "salon": payload.get("salon") or "", "link": f"{base}/app/employees" if base else ""}
    subject, body = _EMAIL_TEXTS[language]
    return OutboundMessage(channel="email", recipient=row.recipient, subject=subject.format(**values),
                           text=body.format(**values))
