"""Duplicate clients in a salon (D5): finding them and what merging one into another would move.

A client card can be shared by several salons, so a merge only ever moves this salon's records of the duplicate to
the kept card and takes the duplicate out of this salon; the card itself stays for any other salon.
"""
from decimal import Decimal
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


# tables whose rows of the duplicate in this salon move to the kept card: (area, table, the salon condition)
MOVES: tuple[tuple[str, str, str], ...] = (
    ("visits", "visits", "business_id = :business"),
    ("notes", "client_notes", "business_id = :business"),
    ("field_values", "client_field_values",
     "field_id IN (SELECT id FROM client_fields WHERE business_id = :business)"),
    ("consents", "marketing_consents", "business_id = :business"),
    ("consent_history", "marketing_consent_events", "business_id = :business"),
    ("loyalty", "loyalty_transactions", "business_id = :business"),
    ("loyalty_promotions", "loyalty_promotions",
     "program_id IN (SELECT id FROM loyalty_programs WHERE business_id = :business)"),
    ("cashback", "client_cashback_balances", "business_id = :business"),
    ("conversations", "conversations", "business_id = :business"),
    ("telegram", "client_telegram_links", "business_id = :business"),
    ("waitlist", "waitlist_entries", "business_id = :business"),
    ("questionnaires", "questionnaire_responses", "business_id = :business"),
    ("online_bookings", "public_booking_requests", "business_id = :business"),
    ("product_usage", "product_usages", "business_id = :business"),
    ("specialists", "client_specialist_relations", "business_id = :business"),
    ("visitor_grants", "visitor_grants", "business_id = :business"),
)
RELATION_FIELDS = ("tags", "preferences", "personal_notes", "loyalty_points", "loyalty_cashback",
                   "birthday_discount", "loyalty_level_id", "online_booking_blocked_at")


def _snapshot(relation: ClientBusinessRelation) -> dict:
    data = {}
    for name in RELATION_FIELDS + ("created_at", "inventory"):
        value = getattr(relation, name)
        if isinstance(value, Decimal):
            value = str(value)   # the journal is JSON; the money goes back exact
        data[name] = value.isoformat() if hasattr(value, "isoformat") else value
    return data


def _restore(relation: ClientBusinessRelation, data: dict) -> None:
    from datetime import datetime
    for name, value in data.items():
        if name in ("online_booking_blocked_at", "created_at") and isinstance(value, str):
            value = datetime.fromisoformat(value)
        elif name == "loyalty_cashback" and isinstance(value, str):
            value = Decimal(value)
        setattr(relation, name, value)


def _relation(db: Session, client_id: int, business_id: int) -> ClientBusinessRelation:
    return db.query(ClientBusinessRelation).filter(ClientBusinessRelation.client_id == client_id,
                                                   ClientBusinessRelation.business_id == business_id).one()


def _join_text(first: Optional[str], second: Optional[str]) -> Optional[str]:
    if not second or second == first:
        return first
    return f"{first}\n{second}" if first else second


def _move_rows(db: Session, business_id: int, keep_id: int, merge_id: int) -> tuple[dict, dict, list]:
    """Move row by row; a row that would clash with the kept card's own (one per field, channel, chat...) stays."""
    moved: dict[str, list[int]] = {}
    left: dict[str, int] = {}
    cashback: list[dict] = []
    params = {"merge": merge_id, "business": business_id}
    for area, table, condition in MOVES:
        ids = [row[0] for row in db.execute(text(
            f"SELECT id FROM {table} WHERE client_id = :merge AND {condition} ORDER BY id"), params)]
        for row_id in ids:
            if table == "client_cashback_balances":
                merged = db.execute(text(
                    "SELECT k.id, m.balance FROM client_cashback_balances m JOIN client_cashback_balances k "
                    "ON k.business_id = m.business_id AND k.currency = m.currency AND k.client_id = :keep "
                    "WHERE m.id = :id"), {"keep": keep_id, "id": row_id}).first()
                if merged is not None:
                    # one balance per currency: add the duplicate's to the kept one, keep its row at zero for undo
                    db.execute(text("UPDATE client_cashback_balances SET balance = balance + :amount WHERE id = :id"),
                               {"amount": merged[1], "id": merged[0]})
                    db.execute(text("UPDATE client_cashback_balances SET balance = 0 WHERE id = :id"), {"id": row_id})
                    cashback.append({"keep_row": merged[0], "merge_row": row_id, "amount": str(merged[1])})
                    continue
            nested = db.begin_nested()
            try:
                db.execute(text(f"UPDATE {table} SET client_id = :keep WHERE id = :id"), {"keep": keep_id, "id": row_id})
                nested.commit()
                moved.setdefault(table, []).append(row_id)
            except Exception:  # a unique clash with the kept card's own row: leave this one where it was
                nested.rollback()
                left[area] = left.get(area, 0) + 1
    return moved, left, cashback


def merge(db: Session, business_id: int, keep: Client, dup: Client, user_id: int):
    from app.api.core.client_tags import edited
    from app.db.models.client_merge import ClientMerge
    keep_relation, dup_relation = _relation(db, keep.id, business_id), _relation(db, dup.id, business_id)
    journal: dict = {"keep_relation": _snapshot(keep_relation), "merge_relation": _snapshot(dup_relation)}
    journal["moved"], journal["left"], journal["cashback"] = _move_rows(db, business_id, keep.id, dup.id)

    keep_tags = [str(t) for t in keep_relation.tags] if isinstance(keep_relation.tags, list) else []
    dup_tags = [str(t) for t in dup_relation.tags] if isinstance(dup_relation.tags, list) else []
    keep_relation.tags = edited(keep_tags, dup_tags)
    keep_relation.preferences = _join_text(keep_relation.preferences, dup_relation.preferences)
    keep_relation.personal_notes = _join_text(keep_relation.personal_notes, dup_relation.personal_notes)
    keep_relation.loyalty_points = (keep_relation.loyalty_points or 0) + (dup_relation.loyalty_points or 0)
    keep_relation.loyalty_cashback = (keep_relation.loyalty_cashback or 0) + (dup_relation.loyalty_cashback or 0)
    keep_relation.birthday_discount = bool(keep_relation.birthday_discount or dup_relation.birthday_discount)
    if keep_relation.online_booking_blocked_at is None and dup_relation.online_booking_blocked_at is not None:
        keep_relation.online_booking_blocked_at = dup_relation.online_booking_blocked_at
    db.delete(dup_relation)

    # the duplicate's phones and emails go onto the kept card only when no other salon shares that card
    journal["contacts_added"] = []
    if not shared(db, keep.id, business_id):
        before = {(c.kind, c.value) for c in keep.contacts}
        for kind, column in (("phone", "contact_phone"), ("email", "contact_email")):
            values = [getattr(dup, column)] + [c.value for c in dup.contacts if c.kind == kind]
            client_contacts.add_contacts(db, keep, kind, values)
        journal["contacts_added"] = sorted([list(item) for item in {(c.kind, c.value) for c in keep.contacts} - before])

    db.flush()
    record = ClientMerge(business_id=business_id, keep_id=keep.id, merge_id=dup.id, journal=journal, created_by=user_id)
    db.add(record)
    db.flush()
    return record


def undo(db: Session, record, keep: Client, dup: Client, user_id: int) -> None:
    from app.api.core.clock import utcnow
    journal = record.journal
    business_id = record.business_id
    for table, ids in journal.get("moved", {}).items():
        if ids:
            db.execute(text(f"UPDATE {table} SET client_id = :merge WHERE id = ANY(:ids) AND client_id = :keep"),
                       {"merge": dup.id, "keep": keep.id, "ids": ids})
    for item in journal.get("cashback", []):
        db.execute(text("UPDATE client_cashback_balances SET balance = balance - :amount WHERE id = :id"),
                   {"amount": item["amount"], "id": item["keep_row"]})
        db.execute(text("UPDATE client_cashback_balances SET balance = :amount WHERE id = :id"),
                   {"amount": item["amount"], "id": item["merge_row"]})
    _restore(_relation(db, keep.id, business_id), journal["keep_relation"])
    restored = ClientBusinessRelation(client_id=dup.id, business_id=business_id)
    _restore(restored, journal["merge_relation"])
    db.add(restored)
    added = {tuple(item) for item in journal.get("contacts_added", [])}
    if added:
        remaining = [client_contacts.ContactValue(c.kind, c.value, c.label, c.is_primary, c.notify)
                     for c in keep.contacts if (c.kind, c.value) not in added]
        client_contacts.set_contacts(db, keep, remaining)
    record.undone_at = utcnow()
    record.undone_by = user_id
    db.flush()
