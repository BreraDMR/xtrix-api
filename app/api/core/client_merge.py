"""Duplicate clients in a salon (D5): finding them and what merging one into another would move.

A client card can be shared by several salons, so a merge only ever moves this salon's records of the duplicate to
the kept card and takes the duplicate out of this salon; the card itself stays for any other salon.
"""
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.core import client_contacts
from app.db.models.client import Client
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.client_contact import ClientContact

# area -> SQL counting the client's rows in this salon (:client, :business)
AREAS: dict[str, str] = {
    "visits": "SELECT count(*) FROM visits WHERE client_id = :client AND business_id = :business AND deleted_at IS NULL",
    "notes": "SELECT count(*) FROM client_notes WHERE client_id = :client AND business_id = :business",
    "field_values": ("SELECT count(*) FROM client_field_values v JOIN client_fields f ON f.id = v.field_id "
                     "WHERE v.client_id = :client AND f.business_id = :business"),
    "consents": "SELECT count(*) FROM marketing_consents WHERE client_id = :client AND business_id = :business",
    "loyalty": "SELECT count(*) FROM loyalty_transactions WHERE client_id = :client AND business_id = :business",
    "cashback": "SELECT count(*) FROM client_cashback_balances WHERE client_id = :client AND business_id = :business",
    "conversations": "SELECT count(*) FROM conversations WHERE client_id = :client AND business_id = :business",
    "telegram": "SELECT count(*) FROM client_telegram_links WHERE client_id = :client AND business_id = :business",
    "waitlist": "SELECT count(*) FROM waitlist_entries WHERE client_id = :client AND business_id = :business",
    "questionnaires": "SELECT count(*) FROM questionnaire_responses WHERE client_id = :client AND business_id = :business",
    "online_bookings": "SELECT count(*) FROM public_booking_requests WHERE client_id = :client AND business_id = :business",
    "product_usage": "SELECT count(*) FROM product_usages WHERE client_id = :client AND business_id = :business",
    "specialists": "SELECT count(*) FROM client_specialist_relations WHERE client_id = :client AND business_id = :business",
}

PHONE_TAIL = 9  # +420 777 123 456 and 777123456 are one number


def _phone_key(value: Optional[str]) -> Optional[str]:
    digits = "".join(ch for ch in (client_contacts.normalize_phone(value) or "") if ch.isdigit())
    if len(digits) < 6:
        return None
    return digits[-PHONE_TAIL:]


def _name_key(name: Optional[str]) -> str:
    return " ".join((name or "").casefold().split())


def salon_clients(db: Session, business_id: int) -> list[Client]:
    ids = db.query(ClientBusinessRelation.client_id).filter(ClientBusinessRelation.business_id == business_id)
    return (db.query(Client).filter(Client.id.in_(ids), Client.deleted_at.is_(None), Client.archived_at.is_(None))
            .order_by(Client.id).all())


def _contacts(db: Session, clients: list[Client]) -> dict[int, dict[str, set[str]]]:
    """Every phone (as its key) and email per client: the card's columns and its extra contacts."""
    found: dict[int, dict[str, set[str]]] = {c.id: {"phone": set(), "email": set()} for c in clients}
    for c in clients:
        if (key := _phone_key(c.contact_phone)) is not None:
            found[c.id]["phone"].add(key)
        if (email := client_contacts.normalize_email(c.contact_email)) is not None:
            found[c.id]["email"].add(email)
    if found:
        for row in db.query(ClientContact).filter(ClientContact.client_id.in_(list(found))):
            if row.kind == "phone" and (key := _phone_key(row.value)) is not None:
                found[row.client_id]["phone"].add(key)
            elif row.kind == "email" and (email := client_contacts.normalize_email(row.value)) is not None:
                found[row.client_id]["email"].add(email)
    return found


def find_duplicates(db: Session, business_id: int) -> list[dict]:
    clients = salon_clients(db, business_id)
    contacts = _contacts(db, clients)
    by_key: dict[tuple[str, str], list[Client]] = {}
    for c in clients:
        for kind in ("phone", "email"):
            for value in contacts[c.id][kind]:
                by_key.setdefault((kind, value), []).append(c)
        if c.birth_date is not None and _name_key(c.full_name):
            by_key.setdefault(("name_birthday", f"{_name_key(c.full_name)}|{c.birth_date.isoformat()}"), []).append(c)
    reasons = {"phone": 0, "email": 1, "name_birthday": 2}
    groups, seen = [], set()
    for (reason, _value), members in sorted(by_key.items(), key=lambda item: (reasons[item[0][0]], item[0][1])):
        ids = frozenset(c.id for c in members)
        if len(ids) < 2 or ids in seen:
            continue
        seen.add(ids)
        groups.append({"reason": reason, "clients": sorted({c.id: c for c in members}.values(), key=lambda c: c.id)})
    return groups


def shared(db: Session, client_id: int, business_id: int) -> bool:
    return db.query(ClientBusinessRelation).filter(ClientBusinessRelation.client_id == client_id,
                                                   ClientBusinessRelation.business_id != business_id).first() is not None


def counts(db: Session, client_id: int, business_id: int) -> dict[str, int]:
    params = {"client": client_id, "business": business_id}
    return {area: int(db.execute(text(sql), params).scalar() or 0) for area, sql in AREAS.items()}


def _tags(db: Session, client_id: int, business_id: int) -> list[str]:
    relation = db.query(ClientBusinessRelation).filter(ClientBusinessRelation.client_id == client_id,
                                                       ClientBusinessRelation.business_id == business_id).first()
    return [str(tag) for tag in relation.tags] if relation and isinstance(relation.tags, list) else []


def preview(db: Session, business_id: int, keep: Client, merge: Client) -> dict:
    from app.api.core.client_tags import edited
    contacts = _contacts(db, [keep, merge])
    to_add = []
    for row in [("phone", merge.contact_phone), ("email", merge.contact_email)] + [
            (c.kind, c.value) for c in db.query(ClientContact).filter(ClientContact.client_id == merge.id)]:
        kind, value = row
        key = _phone_key(value) if kind == "phone" else client_contacts.normalize_email(value)
        if key and key not in contacts[keep.id].get(kind, set()) and value not in to_add:
            to_add.append(client_contacts.normalize(kind, value))
    moves = counts(db, merge.id, business_id)
    return {
        "keep": keep, "merge": merge,
        "moves": [{"area": area, "count": count} for area, count in moves.items() if count],
        "tags_after": edited(_tags(db, keep.id, business_id), _tags(db, merge.id, business_id)),
        "contacts_to_add": [value for value in dict.fromkeys(to_add) if value],
        "keep_card_shared": shared(db, keep.id, business_id),
        "merge_card_shared": shared(db, merge.id, business_id),
    }
