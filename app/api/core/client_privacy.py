"""R15: one client's data for the client who asks (GDPR art. 15, 20) and forgetting them (art. 17).

The export walks the same salon-scoped tables as the salon export (salon_exit._scopes) and keeps the rows
of this client: tables pointing at the client, then tables pointing at those rows (visit items, payments,
chat messages). Work photos, questionnaire attachments and files of client fields (W94) go in as files.

Erasure removes what is personal and keeps the money: visits, payments, loyalty and invoices stay, without
a name (decision 22.11: finance is kept 10 years). A client also served by another salon keeps their card
there; this salon only drops its own part and the link.
"""
import csv
import io
import tempfile
import zipfile
from typing import Optional

from sqlalchemy import LargeBinary, Table, and_, delete, exists, or_, select, update
from sqlalchemy.orm import Session

from app.api.core import client_fields as fields_core
from app.api.core import questionnaire_attachments as files
from app.api.core.clock import utcnow
from app.api.core.salon_exit import SECRET_COLUMN, _cell, _scopes
from app.db.base import Base
from app.db.models.client import Client

ANONYMOUS_NAME = "Deleted client"
# columns that point at the client and mean "this row is about them" (not a referral of somebody else)
CLIENT_COLUMNS = {"client_id", "keep_id", "merge_id"}
FILE_TABLES = ("visit_photos", "questionnaire_attachments")

# rows about the client in this salon that go entirely
ERASED_TABLES = (
    "visit_photos", "visit_work_records", "questionnaire_responses", "conversations", "client_telegram_links",
    "client_telegram_link_tokens", "marketing_consents", "marketing_consent_events", "visit_reviews", "staff_tasks",
    "waitlist_entries", "client_notes", "client_portal_tokens", "client_portal_sessions", "visitor_grants",
    "client_specialist_relations",
)


def _client_conditions(business_id: int, client_id: int) -> dict[str, tuple[Table, object]]:
    """Each salon table with the condition that keeps it to this client in this salon."""
    salon = _scopes(business_id)
    tables = Base.metadata.tables
    found: dict[str, tuple[Table, object]] = {}
    clients = tables["clients"]
    found["clients"] = (clients, clients.c.id == client_id)
    for name, (table, condition) in salon.items():
        direct = [fk.parent == client_id for fk in table.foreign_keys
                  if fk.column.table.name == "clients" and fk.parent.name in CLIENT_COLUMNS]
        if direct and name != "clients":
            found[name] = (table, and_(condition, or_(*direct)))
    # rows hanging off the client's rows: visit items and payments, chat messages, ...
    for _ in range(2):
        for name, (table, condition) in salon.items():
            if name in found:
                continue
            via = []
            for fk in table.foreign_keys:
                parent = fk.column.table.name
                if parent in found and parent != "clients" and fk.column.primary_key:
                    parent_table, parent_condition = found[parent]
                    via.append(fk.parent.in_(select(fk.column).where(parent_condition)))
            if via:
                found[name] = (table, and_(condition, or_(*via)))
    return found


def export_zip(db: Session, business_id: int, client_id: int):
    """A spooled zip: one CSV per table that has something about the client, and their files."""
    out = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    conditions = _client_conditions(business_id, client_id)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, (table, condition) in sorted(conditions.items()):
            columns = [c for c in table.c if not SECRET_COLUMN.search(c.name) and not isinstance(c.type, LargeBinary)]
            if not columns:
                continue
            rows = db.execute(select(*columns).where(condition)
                              .order_by(*(list(table.primary_key.columns) or columns[:1]))).all()
            if not rows:
                continue
            text = io.StringIO()
            writer = csv.writer(text)
            writer.writerow([c.name for c in columns])
            for row in rows:
                writer.writerow([_cell(v) for v in row])
            archive.writestr(f"{name}.csv", "﻿" + text.getvalue())
        write_files(db, archive, {name: conditions[name] for name in FILE_TABLES if name in conditions})
        write_field_files(db, archive, business_id, client_id)
    out.seek(0)
    return out


def write_files(db: Session, archive: zipfile.ZipFile, scopes: dict[str, tuple[Table, object]]) -> None:
    """Work photos and questionnaire attachments as files/<table>/<visit>-<name>; missing files are skipped."""
    for name, (table, condition) in scopes.items():
        used: set[str] = set()
        for row in db.execute(select(table.c.id, table.c.visit_id, table.c.storage_key, table.c.original_filename)
                              .where(condition).order_by(table.c.id)):
            path = _stored(row.storage_key)
            if path is None:
                continue
            entry = f"files/{name}/{row.visit_id}-{files.sanitize_filename(row.original_filename)}"
            if entry in used:
                entry = f"files/{name}/{row.visit_id}-{row.id}-{files.sanitize_filename(row.original_filename)}"
            used.add(entry)
            archive.write(path, entry)


def _field_files(db: Session, business_id: int, client_id: Optional[int] = None) -> list[tuple]:
    """(value row id, client id, field label, stored value) of the salon's file fields that hold a file."""
    t = Base.metadata.tables
    fields, values = t["client_fields"], t["client_field_values"]
    query = (select(values.c.id, values.c.client_id, fields.c.label, values.c.value)
             .join(fields, fields.c.id == values.c.field_id)
             .where(fields.c.business_id == business_id, fields.c.kind == "file").order_by(values.c.id))
    if client_id is not None:
        query = query.where(values.c.client_id == client_id)
    return [row for row in db.execute(query) if fields_core.file_key(row.value)]


def write_field_files(db: Session, archive: zipfile.ZipFile, business_id: int, client_id: Optional[int] = None) -> None:
    """Files of client fields as files/client_fields/<client>-<field>-<name>; missing files are skipped."""
    for row in _field_files(db, business_id, client_id):
        path = _stored(fields_core.file_key(row.value))
        if path is None:
            continue
        label = files.sanitize_filename(row.label)
        name = files.sanitize_filename(str(row.value.get("filename") or "file"))
        archive.write(path, f"files/client_fields/{row.client_id}-{row.id}-{label}-{name}")


def _salon_people(db: Session, business_id: int) -> set[int]:
    from app.db.models.business import Business
    from app.db.models.business_owner import BusinessOwner
    people = {row[0] for row in db.execute(select(BusinessOwner.user_id).where(BusinessOwner.business_id == business_id))}
    owner = db.get(Business, business_id).owner_user_id
    if owner:
        people.add(owner)
    return people


def erase(db: Session, business_id: int, client: Client, actor_id: Optional[int] = None) -> tuple[bool, list[str]]:
    """Forget the client in this salon; returns (card anonymised, file keys to remove after commit).

    The caller commits, then removes the files: a rollback must not leave rows pointing at deleted files.
    """
    t = Base.metadata.tables
    cid = client.id
    visits = t["visits"]
    client_visits = select(visits.c.id).where(visits.c.business_id == business_id, visits.c.client_id == cid)
    keys: list[str] = []
    photos, attachments = t["visit_photos"], t["questionnaire_attachments"]
    keys += [k for (k,) in db.execute(select(photos.c.storage_key).where(
        photos.c.business_id == business_id, photos.c.client_id == cid))]
    keys += [k for (k,) in db.execute(select(attachments.c.storage_key).where(
        attachments.c.business_id == business_id, attachments.c.visit_id.in_(client_visits)))]
    db.execute(delete(attachments).where(attachments.c.business_id == business_id,
                                         attachments.c.visit_id.in_(client_visits)))
    for name in ERASED_TABLES:
        table = t[name]
        db.execute(delete(table).where(table.c.business_id == business_id, table.c.client_id == cid))
    keys += [fields_core.file_key(row.value) for row in _field_files(db, business_id, cid)]
    fields, values = t["client_fields"], t["client_field_values"]
    db.execute(delete(values).where(values.c.client_id == cid, values.c.field_id.in_(
        select(fields.c.id).where(fields.c.business_id == business_id))))
    usages = t["product_usages"]
    db.execute(update(usages).where(usages.c.business_id == business_id, usages.c.client_id == cid)
               .values(notes=None))
    db.execute(update(visits).where(visits.c.business_id == business_id, visits.c.client_id == cid)
               .values(note=None, photo_url=None))
    merges = t["client_merges"]
    db.execute(update(merges).where(merges.c.business_id == business_id,
                                    or_(merges.c.keep_id == cid, merges.c.merge_id == cid)).values(journal={}))
    journal = t["business_audit_events"]
    db.execute(update(journal).where(journal.c.business_id == business_id, journal.c.entity_type == "client",
                                     journal.c.entity_id == cid).values(changes=None))
    relations = t["client_business_relations"]
    shared = db.execute(select(exists().where(relations.c.client_id == cid,
                                              relations.c.business_id != business_id))).scalar()
    if shared:
        # the other salon keeps its client; this one lets go
        db.execute(delete(relations).where(relations.c.business_id == business_id, relations.c.client_id == cid))
        if client.owner_id in _salon_people(db, business_id) | ({actor_id} if actor_id else set()):
            client.owner_id = None
        return False, keys
    db.execute(update(relations).where(relations.c.business_id == business_id, relations.c.client_id == cid)
               .values(personal_notes=None, tags=None, preferences=None, inventory=None))
    for name in ("client_contacts", "medical_profiles"):
        db.execute(delete(t[name]).where(t[name].c.client_id == cid))
    client.full_name = ANONYMOUS_NAME
    client.birth_date = client.gender = client.contact_phone = client.contact_email = None
    client.location_lat = client.location_lon = client.qr_code = client.access_password = None
    client.qr_failed_attempts, client.qr_locked_until = 0, None
    client.deleted_at = client.deleted_at or utcnow()
    return True, keys


# salon-wide rows with people's data that go when a salon is erased on request (R16), beyond its clients' rows
SALON_ERASED_TABLES = (
    "conversations", "waitlist_entries", "questionnaire_responses", "visit_work_records", "visit_photos",
    "questionnaire_attachments", "client_notes", "visit_reviews", "marketing_consent_events",
    "telegram_join_requests", "notification_outbox", "import_batches",
)


def wipe_salon(db: Session, business_id: int) -> list[str]:
    """R16: forget everybody of a salon whose owner asked for it; returns file keys to remove after commit. The caller commits."""
    t = Base.metadata.tables
    relations = t["client_business_relations"]
    keys: list[str] = []
    client_ids = db.execute(select(relations.c.client_id).where(relations.c.business_id == business_id)
                            .order_by(relations.c.client_id)).scalars().all()
    for client_id in client_ids:
        person = db.get(Client, client_id)
        if person is not None:
            keys += erase(db, business_id, person)[1]
    # what is left without a client: leads, waitlist and questionnaires of unknown people, files of old visits
    for name in FILE_TABLES:
        table = t[name]
        keys += [k for (k,) in db.execute(select(table.c.storage_key).where(table.c.business_id == business_id))]
    # field files of people no longer linked to the salon (their values outlive the link)
    field_rows = _field_files(db, business_id)
    keys += [fields_core.file_key(row.value) for row in field_rows]
    if field_rows:
        values = t["client_field_values"]
        db.execute(delete(values).where(values.c.id.in_([row.id for row in field_rows])))
    for name in SALON_ERASED_TABLES:
        table = t[name]
        db.execute(delete(table).where(table.c.business_id == business_id))
    visits = t["visits"]
    db.execute(update(visits).where(visits.c.business_id == business_id).values(note=None, photo_url=None))
    journal = t["business_audit_events"]
    db.execute(update(journal).where(journal.c.business_id == business_id, journal.c.entity_type == "client")
               .values(changes=None))
    return keys


def _stored(key: Optional[str]):
    try:
        return files.stored_path(key) if key else None
    except (files.UploadsUnavailable, ValueError, OSError):
        return None


def remove_files(keys: list[str]) -> int:
    removed = 0
    for key in keys:
        if _stored(key) is not None:
            files.remove(key)
            removed += int(_stored(key) is None)
    return removed
