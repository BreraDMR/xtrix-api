"""Our own invoice for every subscription payment (decision 22.11: own series, no Fakturoid)."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from fpdf import FPDF
from fpdf.enums import XPos, YPos
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.core.clock import utcnow
from app.api.core.config import settings
from app.db.models.business import Business
from app.db.models.invoice import Invoice, InvoiceSeries
from app.db.models.subscription import Subscription
from app.db.models.transaction import Transaction

FONTS = Path(__file__).resolve().parents[2] / "assets" / "fonts"
CENT = Decimal("0.01")


def seller_details() -> dict | None:
    name, address, ico = (settings.invoice_seller_name.strip(), settings.invoice_seller_address.strip(),
                          settings.invoice_seller_ico.strip())
    if not (name and address and ico):
        return None
    return {"name": name, "address": address, "ico": ico, "dic": settings.invoice_seller_dic.strip() or None,
            "registry": settings.invoice_seller_registry.strip() or None,
            "vat_payer": settings.invoice_seller_vat_payer}


def _next_sequence(db: Session, year: int) -> int:
    # the row lock makes the series gapless: a rolled back payment gives its number back
    db.execute(insert(InvoiceSeries).values(year=year, last_number=0).on_conflict_do_nothing())
    series = db.query(InvoiceSeries).filter_by(year=year).with_for_update().populate_existing().one()
    series.last_number += 1
    return series.last_number


def _local_date(moment: datetime) -> date:
    return moment.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(settings.invoice_timezone)).date()


def _period(stripe_invoice) -> str | None:
    lines = (stripe_invoice.get("lines") or {}).get("data") or []
    period = (lines[0].get("period") if lines else None) or {}
    start, end = period.get("start"), period.get("end")
    if not (start and end):
        return None
    days = [_local_date(datetime.fromtimestamp(value, timezone.utc).replace(tzinfo=None)) for value in (start, end)]
    return " – ".join(day.strftime("%d.%m.%Y") for day in days)


def _billing_salon(db: Session, user) -> Business | None:
    """The salon that buys the subscription: an owner with several salons (N3) pays once, as their first one."""
    first = (db.query(Business).filter(Business.owner_user_id == user.id, Business.deleted_at.is_(None))
             .order_by(Business.id).first())
    if first is not None:
        return first
    return db.get(Business, user.business_id) if user.business_id else None


def issue_for_payment(db: Session, sub: Subscription, transaction: Transaction, stripe_invoice) -> Invoice | None:
    """Issue the invoice for a succeeded payment once; None when the seller is not configured or nothing was paid."""
    seller = seller_details()
    total = (Decimal(int(stripe_invoice.get("amount_paid") or 0)) / 100).quantize(CENT)
    if seller is None or total <= 0:
        return None
    existing = db.query(Invoice).filter_by(transaction_id=transaction.id).first()
    if existing is not None:
        return existing
    invoice = _new_invoice(db, sub.user, transaction, seller, total, (stripe_invoice.get("currency") or "eur").upper(),
                           [{"description": f"Xtrix — {sub.plan.name}", "period": _period(stripe_invoice),
                             "total": str(total)}])
    invoice.paid_at = utcnow()
    return _finish(db, invoice)


def _new_invoice(db: Session, user, transaction: Transaction, seller: dict, total: Decimal, currency: str,
                 lines: list, *, due_days: int = 0, method: str = "card") -> Invoice:
    business = _billing_salon(db, user)
    buyer = {"name": (business.billing_name or business.name) if business else user.full_name,
             "address": (business.billing_address or business.address) if business else None,
             "ico": business.ico if business else None, "dic": business.dic if business else None}
    issued = _local_date(utcnow())
    sequence = _next_sequence(db, issued.year)
    invoice = Invoice(
        user_id=user.id, business_id=business.id if business else None, transaction_id=transaction.id,
        number=f"{issued.year}{sequence:06d}", year=issued.year, sequence=sequence,
        issued_on=issued, supplied_on=issued, due_on=issued + timedelta(days=due_days),
        currency=currency, total=total, seller=seller, buyer=buyer, lines=lines, method=method,
    )
    return invoice


def _finish(db: Session, invoice: Invoice) -> Invoice:
    if invoice.seller["vat_payer"]:
        rate = Decimal(settings.invoice_vat_rate)
        invoice.vat_rate = rate
        invoice.base = (invoice.total * 100 / (100 + rate)).quantize(CENT, ROUND_HALF_UP)
        invoice.vat = invoice.total - invoice.base
    invoice.pdf = render_pdf(invoice)
    db.add(invoice)
    db.flush()
    return invoice


# --- bank transfer (I3) ---------------------------------------------------------------------------

class BankTransferError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def unpaid_bank_invoice(db: Session, user_id: int) -> Invoice | None:
    return (db.query(Invoice).filter(Invoice.user_id == user_id, Invoice.method == "bank_transfer",
                                     Invoice.paid_at.is_(None)).first())


def issue_bank_transfer(db: Session, user, plan) -> Invoice:
    """An invoice to pay by transfer; the plan works until it is due. The caller commits."""
    seller = seller_details()
    account = settings.invoice_bank_account.strip()
    if settings.pilot_mode_enabled or seller is None or not account:
        raise BankTransferError("bank_transfer_unavailable")
    if unpaid_bank_invoice(db, user.id) is not None:
        # one open invoice at a time, so asking again is not a way to keep the CRM open for free
        raise BankTransferError("bank_transfer_unpaid_invoice")
    from app.api.core import subscription_prices
    # R23: the payer's locked price (a told rise only once it is due), the plan's for a new payer
    total = subscription_prices.price_for(db, user.id, plan)
    if plan.is_trial or total <= 0:
        raise BankTransferError("bank_transfer_plan")
    subscription_prices.lock_price(db, user.id, plan, total)
    days = settings.invoice_transfer_days
    sub = Subscription(user_id=user.id, plan_id=plan.id, status="active", provider="bank_transfer",
                       current_period_end=utcnow() + timedelta(days=days))
    db.add(sub)
    db.flush()
    transaction = Transaction(subscription_id=sub.id, amount=float(total), currency=(plan.currency or "eur").lower(),
                              payment_method="bank_transfer", status="pending", provider="bank_transfer",
                              description=f"Xtrix — {plan.name}")
    db.add(transaction)
    db.flush()
    sub.last_transaction_id = transaction.id
    invoice = _new_invoice(db, user, transaction, {**seller, "bank_account": account}, total,
                           (plan.currency or "eur").upper(), [{"description": f"Xtrix — {plan.name}", "period": None,
                                                              "total": str(total)}],
                           due_days=days, method="bank_transfer")
    return _finish(db, invoice)


def mark_paid(db: Session, invoice: Invoice) -> None:
    """The money came: the plan runs its full period from the issue date. The caller commits."""
    transaction = db.get(Transaction, invoice.transaction_id)
    sub = db.get(Subscription, transaction.subscription_id)
    invoice.paid_at = utcnow()
    transaction.status = "succeeded"
    sub.status = "active"
    sub.current_period_end = datetime.combine(invoice.issued_on, time()) + timedelta(days=sub.plan.period_days)
    from app.api.core import sms_packs
    sms_packs.gift_for_first_payment(db, sub, transaction)


def unpaid_after_due(db: Session, sub: Subscription) -> bool:
    """A bank transfer subscription whose invoice is still open."""
    if sub.provider != "bank_transfer":
        return False
    return (db.query(Invoice.id).join(Transaction, Transaction.id == Invoice.transaction_id)
            .filter(Transaction.subscription_id == sub.id, Invoice.paid_at.is_(None)).first()) is not None


def _money(value, currency: str) -> str:
    whole, cents = f"{Decimal(value):.2f}".split(".")
    groups = f"{int(whole):,}".replace(",", " ")
    return f"{groups},{cents} {currency}"


def render_pdf(invoice: Invoice) -> bytes:
    pdf = FPDF(format="A4")
    pdf.set_margins(18, 18, 18)
    pdf.add_font("DejaVu", "", str(FONTS / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
    pdf.add_page()
    width = pdf.epw
    seller, buyer = invoice.seller, invoice.buyer

    def line(text: str, size: float = 9.5, bold: bool = False, w: float = 0, h: float = 5.2):
        pdf.set_font("DejaVu", "B" if bold else "", size)
        pdf.multi_cell(w or width, h, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    title = "Faktura – daňový doklad / Tax invoice" if seller.get("vat_payer") else "Faktura / Invoice"
    line(title, 17, True, h=9)
    line(f"Číslo / Number: {invoice.number}", 11, True, h=7)
    pdf.ln(4)

    top = pdf.get_y()
    half = width / 2 - 4
    for x, heading, party in ((pdf.l_margin, "Dodavatel / Supplier", seller),
                              (pdf.l_margin + width / 2 + 4, "Odběratel / Customer", buyer)):
        pdf.set_xy(x, top)
        rows = [party["name"], *(party.get("address") or "").splitlines()]
        if party.get("ico"):
            rows.append(f"IČO: {party['ico']}")
        if party.get("dic"):
            rows.append(f"DIČ: {party['dic']}")
        if party.get("registry"):
            rows.append(party["registry"])
        if party is seller and not seller.get("vat_payer"):
            rows.append("Neplátce DPH / Not a VAT payer")
        pdf.set_font("DejaVu", "B", 8.5)
        pdf.multi_cell(half, 5, heading.upper(), new_x=XPos.LEFT, new_y=YPos.NEXT)
        pdf.set_font("DejaVu", "", 10)
        pdf.multi_cell(half, 5.2, "\n".join(row for row in rows if row), new_x=XPos.LEFT, new_y=YPos.NEXT)
        if party is seller:
            seller_bottom = pdf.get_y()
    pdf.set_y(max(pdf.get_y(), seller_bottom) + 6)

    dates = [("Datum vystavení / Issued", invoice.issued_on), ("Datum zdanitelného plnění / Supply date", invoice.supplied_on),
             ("Datum splatnosti / Due", invoice.due_on)]
    for label, day in dates:
        pdf.set_font("DejaVu", "", 9.5)
        pdf.cell(width * 0.55, 5.6, label)
        pdf.cell(width * 0.45, 5.6, day.strftime("%d.%m.%Y"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("DejaVu", "", 9.5)
    pdf.cell(width * 0.55, 5.6, "Způsob úhrady / Payment")
    if invoice.method == "bank_transfer":
        pdf.cell(width * 0.45, 5.6, "Převodem / Bank transfer", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        for label, value in (("Účet / Account", seller.get("bank_account") or ""),
                             ("Variabilní symbol / Reference", invoice.number)):
            pdf.cell(width * 0.55, 5.6, label)
            pdf.cell(width * 0.45, 5.6, value, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    else:
        pdf.cell(width * 0.45, 5.6, "Uhrazeno kartou / Paid by card", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(6)

    pdf.set_font("DejaVu", "B", 9)
    pdf.cell(width * 0.75, 7, "Položka / Item", border="B")
    pdf.cell(width * 0.25, 7, "Částka / Amount", border="B", align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    for item in invoice.lines:
        text = item["description"] + (f"\n{item['period']}" if item.get("period") else "")
        y = pdf.get_y()
        pdf.set_font("DejaVu", "", 10)
        pdf.multi_cell(width * 0.75, 5.6, text, new_x=XPos.RIGHT, new_y=YPos.TOP)
        pdf.cell(width * 0.25, 5.6, _money(item["total"], invoice.currency), align="R")
        pdf.set_y(max(pdf.get_y(), y + 5.6 * (2 if item.get("period") else 1)) + 2)
    pdf.ln(3)

    def total_row(label: str, value: str, bold: bool = False):
        pdf.set_font("DejaVu", "B" if bold else "", 11 if bold else 9.5)
        pdf.cell(width * 0.6, 6.5, "")
        pdf.cell(width * 0.2, 6.5, label)
        pdf.cell(width * 0.2, 6.5, value, align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    if invoice.vat_rate is not None:
        total_row("Základ / Net", _money(invoice.base, invoice.currency))
        total_row(f"DPH / VAT {Decimal(invoice.vat_rate).normalize():f} %", _money(invoice.vat, invoice.currency))
    total_row("Celkem / Total", _money(invoice.total, invoice.currency), bold=True)
    return bytes(pdf.output())
