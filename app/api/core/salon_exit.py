"""R12: an owner leaves Xtrix without calling support - a full export and a delayed, cancellable closing.

docs/resheniya.md (23.12.2026): a salon that left is archived after 90 days, not erased. Until then the owner can
change their mind; the booking link and the gift shop close the moment they ask. The data is erased only at the
owner's written request, by hand (scripts/erase_salon.py).
"""
import csv
import io
import json
import re
import tempfile
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import LargeBinary, Table, select
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.logger import logger
from app.db.base import Base
from app.db.models.business import Business

GRACE = timedelta(days=90)

# Sign-in, billing of Xtrix itself, delivery queues and one-time links: not the salon's records.
SKIP_TABLES = {
    "subscriptions", "transactions", "subscription_plans", "invoice_series", "stripe_checkout_state",
    "audit_logs", "notification_log", "notification_outbox", "calendar_feeds", "user_preferences",
    "google_identities", "telegram_links", "salon_telegram_updates", "telegram_updates", "visitor_claims",
    "sms_balances", "sms_ledger",
}
SKIP_SUFFIXES = ("_tokens", "_sessions", "_nonces", "_jobs", "_codes")
SKIP_PREFIXES = ("visitor_", "google_")
# Secrets and one-time handles never leave, whoever asks.
SECRET_COLUMN = re.compile(
    r"password|secret|token|_hash$|digest|totp|cipher|encrypt|^key_id$|storage_key|request_key|refund_key"
    r"|idempotency_key|event_key|dedupe_key", re.I)


def _skipped(name: str) -> bool:
    return name in SKIP_TABLES or name.endswith(SKIP_SUFFIXES) or name.startswith(SKIP_PREFIXES)


def _business_column(table: Table):
    if "business_id" in table.c:
        return table.c.business_id
    for fk in table.foreign_keys:
        if fk.column.table.name == "businesses" and fk.parent.table is table:
            return fk.parent
    return None


def _scopes(business_id: int) -> dict[str, tuple[Table, object]]:
    """Each exported table with the condition that keeps it to this salon.

    Tables with a business column come first. The rest follow a foreign key to an exported table, preferring
    a parent owned by the salon over people (users, clients), who can be shared with the owner's other salons.
    """
    tables = Base.metadata.tables
    relations = tables["client_business_relations"]
    scopes: dict[str, tuple[Table, object]] = {
        "businesses": (tables["businesses"], tables["businesses"].c.id == business_id),
        "clients": (tables["clients"], tables["clients"].c.id.in_(
            select(relations.c.client_id).where(relations.c.business_id == business_id))),
    }
    for name, table in tables.items():
        column = _business_column(table)
        if name not in scopes and column is not None and not _skipped(name):
            scopes[name] = (table, column == business_id)
    people = {"users", "clients"}
    changed = True
    while changed:
        changed = False
        for name, table in tables.items():
            if name in scopes or _skipped(name):
                continue
            links = [fk for fk in table.foreign_keys if fk.column.table.name in scopes and fk.column.table.name != name]
            if not links:
                continue
            fk = sorted(links, key=lambda f: (f.column.table.name in people, f.column.table.name))[0]
            _, condition = scopes[fk.column.table.name]
            scopes[name] = (table, fk.parent.in_(select(fk.column).where(condition)))
            changed = True
    return scopes


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


README = """Xtrix - salon data export
=========================

One CSV file per table. tables.json lists every table with its columns, their types and the number of rows.

- Encoding: UTF-8 with a BOM (Excel opens it with the right letters), comma-separated, first row = column names.
- Excel: where the list separator is a semicolon (Czech, Polish, German, Russian settings) a double click puts
  every row into one column. Open the file through Data -> From Text/CSV and choose Comma as the delimiter.
- Dates and times: ISO 8601 (2026-12-23T09:30:00), times in UTC unless a column says otherwise; the salon's
  own time zone is in businesses.csv (timezone).
- Money and other decimals: a dot as the decimal separator, no thousands separator; the currency is in its own
  column next to the amount (currency, currency_snapshot ...).
- Lists and structured values (tags, settings): JSON inside the cell.
- Empty cell = no value.
- files/<table>/<visit>-<name>: work photos and questionnaire attachments, when the export includes them.
  files/client_fields/...: files kept in the salon's own client fields.
- Left out on purpose: passwords, sign-in and one-time tokens, two-factor secrets, delivery queues and Xtrix's
  own billing - they are not the salon's records.
- Rows point to each other by id (visits.client_id -> clients.id and so on).

Formát exportu (česky)
----------------------

Jeden soubor CSV na tabulku; tables.json popisuje tabulky, sloupce, jejich typy a počet řádků.
Kódování UTF-8 s BOM, oddělovač čárka, první řádek jsou názvy sloupců. V Excelu s českým nastavením (oddělovač
seznamu středník) soubor neotvírejte dvojklikem, ale přes Data -> Z textu/CSV a jako oddělovač zvolte čárku. Data a časy ve formátu ISO 8601, časy v UTC
(časové pásmo salonu je v businesses.csv). Desetinná tečka, měna ve vlastním sloupci. Seznamy a nastavení jako JSON
v buňce. Prázdná buňka = bez hodnoty. Složka files/ obsahuje fotky prací a přílohy dotazníků, pokud jsou v exportu.
Hesla, přihlašovací a jednorázové tokeny, tajemství dvoufázového ověření, fronty doručování a vlastní fakturace
Xtrix v exportu záměrně nejsou.
"""
FORMAT_VERSION = 1


def _column_type(column) -> str:
    from sqlalchemy import JSON, Boolean, Date, DateTime, Float, Integer, Numeric, String, Text
    kinds = ((Boolean, "boolean"), (DateTime, "datetime"), (Date, "date"), (Integer, "integer"),
             (Numeric, "decimal"), (Float, "decimal"), (JSON, "json"), (Text, "text"), (String, "text"))
    for kind, name in kinds:
        if isinstance(column.type, kind):
            return name
    if type(column.type).__name__.upper() == "JSONB":
        return "json"
    return type(column.type).__name__.lower()


def export_zip(db: Session, business_id: int, *, include_files: bool = True, skip: frozenset[str] = frozenset()):
    """A spooled zip with one CSV per table; the caller streams and closes it.

    `skip` leaves whole tables out, `include_files=False` the files themselves (D10 scheduled exports).
    """
    out = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    manifest: dict[str, dict] = {}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, (table, condition) in sorted(_scopes(business_id).items()):
            if name in skip:
                continue
            columns = [c for c in table.c if not SECRET_COLUMN.search(c.name) and not isinstance(c.type, LargeBinary)]
            if not columns:
                continue
            order = list(table.primary_key.columns) or columns[:1]
            text = io.StringIO()
            writer = csv.writer(text)
            writer.writerow([c.name for c in columns])
            rows = 0
            for row in db.execute(select(*columns).where(condition).order_by(*order)):
                writer.writerow([_cell(v) for v in row])
                rows += 1
            # BOM: Excel opens UTF-8 CSV with the right letters only with it
            archive.writestr(f"{name}.csv", "﻿" + text.getvalue())
            manifest[name] = {"columns": [{"name": c.name, "type": _column_type(c)} for c in columns],
                              "rows": rows}
        # R16: the files themselves, not only their rows
        if include_files:
            from app.api.core.client_privacy import FILE_TABLES, write_field_files, write_files
            tables = Base.metadata.tables
            write_files(db, archive, {name: (tables[name], tables[name].c.business_id == business_id)
                                      for name in FILE_TABLES})
            write_field_files(db, archive, business_id)
        # W43: what is inside and how to read it
        archive.writestr("README.txt", README)
        archive.writestr("tables.json", json.dumps(
            {"format_version": FORMAT_VERSION, "business_id": business_id, "exported_at": utcnow().isoformat(),
             "tables": manifest}, ensure_ascii=False, indent=2))
    out.seek(0)
    return out


def _owner_keeps_another_salon(db: Session, business: Business, owner_id: int) -> bool:
    from app.db.models.business_owner import BusinessOwner
    co_owned = select(BusinessOwner.business_id).where(BusinessOwner.user_id == owner_id)
    return db.query(Business.id).filter(
        Business.id != business.id, Business.deleted_at.is_(None), Business.deletion_scheduled_for.is_(None),
        (Business.owner_user_id == owner_id) | Business.id.in_(co_owned)).first() is not None


def _end_plan(db: Session, business: Business, owner_id: int) -> None:
    """The plan stops renewing; what is paid for stays usable until the period ends."""
    from app.api.core import stripe_billing, subscription_cancel_mail
    from app.api.crud import crud_subscription
    if _owner_keeps_another_salon(db, business, owner_id):
        return
    sub = crud_subscription.get_active_subscription(db, owner_id)
    if sub is None or sub.cancel_at_period_end or sub.is_trial:
        return
    if sub.provider == "stripe":
        stripe_billing.cancel(db, sub, at_period_end=True)
    else:
        crud_subscription.cancel_subscription(db, sub.id, cancel_at_period_end=True, user_id=owner_id)
    # the same written "no more charges" as a cancel on the subscription page (W14); the worker delivers it
    db.refresh(sub)
    try:
        with db.begin_nested():
            subscription_cancel_mail.queue(db, sub)
    except Exception as e:  # the salon closes anyway; a missing letter must not undo it
        logger.error(f"Cancellation letter for subscription {sub.id} not queued on salon exit: {e}")


def request_deletion(db: Session, business: Business, owner_id: int, now: datetime | None = None) -> Business:
    now = now or utcnow()
    if business.deletion_scheduled_for is None:
        business.deletion_requested_at = now
        business.deletion_scheduled_for = now + GRACE
        business.deletion_requested_by = owner_id
        db.flush()
        _end_plan(db, business, owner_id)
    db.commit()
    db.refresh(business)
    return business


def cancel_deletion(db: Session, business: Business) -> Business:
    business.deletion_requested_at = business.deletion_scheduled_for = business.deletion_requested_by = None
    db.commit()
    db.refresh(business)
    return business


def run(db: Session, now: datetime | None = None) -> int:
    """Archive the salons whose date has come, one transaction each: closed for everybody, data untouched."""
    now = now or utcnow()
    due = db.execute(select(Business.id).where(Business.deleted_at.is_(None),
                                               Business.deletion_scheduled_for <= now)).scalars().all()
    done = 0
    for business_id in due:
        business = db.get(Business, business_id, with_for_update=True)
        if business is None or business.deleted_at is not None or business.deletion_scheduled_for is None \
                or business.deletion_scheduled_for > now:
            db.rollback()
            continue
        business.deleted_at = now
        db.commit()
        logger.info(f"salon {business_id} archived at the owner's request of {business.deletion_requested_at}")
        done += 1
    return done


def erase_now(db: Session, business_id: int, confirm_name: str) -> int:
    """R16: forget the salon's people for good, archived or not; visits and money stay. Returns files removed."""
    from app.api.core import client_privacy
    business = db.get(Business, business_id, with_for_update=True)
    if business is None or confirm_name.strip().casefold() != (business.name or "").strip().casefold():
        db.rollback()
        raise ValueError("no salon with this id and name")
    if business.deleted_at is None:
        if business.owner_user_id:
            _end_plan(db, business, business.owner_user_id)
        business.deleted_at = utcnow()
    keys = client_privacy.wipe_salon(db, business_id)
    db.commit()
    removed = client_privacy.remove_files(keys)
    logger.info(f"salon {business_id} erased on request; {removed} files removed")
    return removed


def run_scheduled() -> int:
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        return run(db)
    finally:
        db.close()
