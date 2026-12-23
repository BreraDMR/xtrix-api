"""The salon's money accounts (I3): cash desk, bank, terminal; transfers, manual entries, statements, bank imports."""
from datetime import date, datetime, time
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import bank_statements
from app.api.core import money_accounts as core
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.db.models.business import Business
from app.db.models.money_account import MoneyAccount, MoneyAccountEntry
from app.db.models.user import User
from app.schemas.money_account import (MoneyAccountCreate, MoneyAccountOut, MoneyAccountUpdate, MoneyEntryIn,
                                       MoneyTransferIn, StatementImportOut, StatementOut)

router = APIRouter()


def _salon(db: Session, current_user: User, locale: str, *, lock: bool = False, level: Optional[str] = None) -> Business:
    # money accounts are the owners' (like expenses categories and gift offers), and since W53 of staff whose
    # role gives "money": view reads, edit changes (a write locks the salon row)
    if current_user.role == "business_owner" and current_user.business_id:
        business_id = current_user.business_id
    else:
        from app.api.core.section_access import money_business_id
        business_id = money_business_id(db, current_user, level or ("edit" if lock else "view"))
        if not business_id:
            raise HTTPException(status_code=403, detail=_("not_allowed", locale))
    query = db.query(Business).filter(Business.id == business_id)
    salon = (query.with_for_update() if lock else query).first()
    if salon is None:
        raise HTTPException(status_code=404, detail=_("business_not_found", locale))
    return salon


def _account(db: Session, salon: Business, account_id: int, locale: str) -> MoneyAccount:
    account = db.query(MoneyAccount).filter(MoneyAccount.id == account_id,
                                            MoneyAccount.business_id == salon.id).first()
    if account is None:
        raise HTTPException(status_code=404, detail=_("account_not_found", locale))
    return account


def _out(db: Session, account: MoneyAccount) -> MoneyAccountOut:
    return MoneyAccountOut(id=account.id, name=account.name, kind=account.kind, currency=account.currency,
                           payment_methods=list(account.payment_methods or []),
                           opening_balance=account.opening_balance, opening_date=account.opening_date,
                           balance=core.balance(db, account), archived=account.archived_at is not None)


@router.get("", response_model=List[MoneyAccountOut], summary="Money accounts of the salon")
def list_accounts(include_archived: bool = False, db: Session = Depends(deps.get_db),
                  current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    salon = _salon(db, current_user, locale)
    query = db.query(MoneyAccount).filter(MoneyAccount.business_id == salon.id)
    if not include_archived:
        query = query.filter(MoneyAccount.archived_at.is_(None))
    return [_out(db, account) for account in query.order_by(MoneyAccount.id)]


@router.post("", response_model=MoneyAccountOut, status_code=201, summary="Open a money account")
def create_account(body: MoneyAccountCreate, db: Session = Depends(deps.get_db),
                   current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    salon = _salon(db, current_user, locale, lock=True)
    methods = sorted(set(body.payment_methods))
    if core.method_taken(db, salon.id, methods):
        raise HTTPException(status_code=409, detail=_("account_method_taken", locale))
    account = MoneyAccount(business_id=salon.id, name=body.name.strip(), kind=body.kind,
                           currency=body.currency or salon.currency or "EUR", payment_methods=methods,
                           opening_balance=body.opening_balance, opening_date=body.opening_date or utcnow().date())
    db.add(account)
    db.commit()
    db.refresh(account)
    return _out(db, account)


@router.get("/{account_id}", response_model=MoneyAccountOut, summary="A money account with its balance")
def get_account(account_id: int, db: Session = Depends(deps.get_db),
                current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    salon = _salon(db, current_user, locale)
    return _out(db, _account(db, salon, account_id, locale))


@router.put("/{account_id}", response_model=MoneyAccountOut, summary="Rename, re-map or archive an account")
def update_account(account_id: int, body: MoneyAccountUpdate, db: Session = Depends(deps.get_db),
                   current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    salon = _salon(db, current_user, locale, lock=True)
    account = _account(db, salon, account_id, locale)
    if body.name is not None:
        account.name = body.name.strip()
    if body.payment_methods is not None:
        methods = sorted(set(body.payment_methods))
        if core.method_taken(db, salon.id, methods, except_id=account.id):
            raise HTTPException(status_code=409, detail=_("account_method_taken", locale))
        account.payment_methods = methods
    if body.archived is not None:
        account.archived_at = utcnow() if body.archived else None
        if not body.archived and core.method_taken(db, salon.id, list(account.payment_methods or []),
                                                   except_id=account.id):
            raise HTTPException(status_code=409, detail=_("account_method_taken", locale))
    db.commit()
    db.refresh(account)
    return _out(db, account)


@router.post("/transfers", response_model=List[MoneyAccountOut], status_code=201, summary="Move money between accounts")
def transfer(body: MoneyTransferIn, db: Session = Depends(deps.get_db),
             current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    salon = _salon(db, current_user, locale, lock=True)
    source = _account(db, salon, body.from_account_id, locale)
    target = _account(db, salon, body.to_account_id, locale)
    if source.id == target.id or source.currency != target.currency:
        # no currency exchange here: record it as two manual entries with their own amounts
        raise HTTPException(status_code=422, detail=_("account_transfer_invalid", locale))
    when = body.occurred_at or utcnow()
    note = body.note.strip() if body.note else None
    db.add_all([
        MoneyAccountEntry(business_id=salon.id, account_id=source.id, kind="transfer", amount=-body.amount,
                          counterpart_account_id=target.id, note=note, occurred_at=when, created_by_id=current_user.id),
        MoneyAccountEntry(business_id=salon.id, account_id=target.id, kind="transfer", amount=body.amount,
                          counterpart_account_id=source.id, note=note, occurred_at=when, created_by_id=current_user.id),
    ])
    db.commit()
    return [_out(db, source), _out(db, target)]


@router.post("/{account_id}/entries", response_model=MoneyAccountOut, status_code=201,
             summary="Manual income (+) or outgoing (-) with a reason")
def add_entry(account_id: int, body: MoneyEntryIn, db: Session = Depends(deps.get_db),
              current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    salon = _salon(db, current_user, locale, lock=True)
    account = _account(db, salon, account_id, locale)
    if body.amount == 0:
        raise HTTPException(status_code=422, detail=_("account_entry_zero", locale))
    db.add(MoneyAccountEntry(business_id=salon.id, account_id=account.id, kind="manual", amount=body.amount,
                             note=body.reason.strip(), occurred_at=body.occurred_at or utcnow(),
                             created_by_id=current_user.id))
    db.commit()
    return _out(db, account)


@router.get("/{account_id}/statement", response_model=StatementOut, summary="Movements with a running balance")
def get_statement(account_id: int, date_from: Optional[date] = Query(None), date_to: Optional[date] = Query(None),
                  db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                  locale: str = Depends(deps.get_locale)):
    salon = _salon(db, current_user, locale)
    return core.statement(db, _account(db, salon, account_id, locale), date_from, date_to)


@router.post("/{account_id}/import", response_model=StatementImportOut,
             summary="Reconcile a bank statement (CSV or ABO/GPC) and, when applied, store the unexplained lines")
async def import_statement(account_id: int, file: UploadFile = File(..., description="CSV or GPC, up to 1 MB"),
                           apply: bool = Query(False, description="Store the `new` lines as the account's entries"),
                           db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                           locale: str = Depends(deps.get_locale)):
    content = await file.read(bank_statements.MAX_BYTES + 1)
    salon = _salon(db, current_user, locale, lock=apply, level="edit")
    account = _account(db, salon, account_id, locale)
    try:
        kind, bank_lines = bank_statements.parse(content)
    except bank_statements.StatementError as exc:
        raise HTTPException(status_code=exc.status_code, detail=_(exc.code, locale)) from None
    rows = core.reconcile(db, account, bank_lines)
    created = 0
    if apply:
        for row in rows:
            if row["status"] != "new" or row["amount"] == 0:
                continue
            db.add(MoneyAccountEntry(business_id=salon.id, account_id=account.id, kind="import", amount=row["amount"],
                                     note=row["note"], external_ref=row["external_ref"],
                                     occurred_at=datetime.combine(row["date"], time(12)),
                                     created_by_id=current_user.id))
            created += 1
        db.commit()
    count = {status: sum(1 for row in rows if row["status"] == status) for status in ("matched", "new", "duplicate")}
    return StatementImportOut(format=kind, lines=rows, matched=count["matched"], new=count["new"],
                              duplicates=count["duplicate"], created=created)
