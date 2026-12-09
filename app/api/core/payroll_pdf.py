"""F4: a payroll calculation as a PDF - the period, the master, the lines (F2), adjustments, payments and what is
left to pay. DejaVu covers Cyrillic and Czech; the labels follow the reader's language."""
from decimal import Decimal
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos

FONTS = Path(__file__).resolve().parents[2] / "assets" / "fonts"

LABELS = {
    'en': {'title': 'Payroll statement', 'draft': 'Draft', 'accrued': 'Accrued', 'master': 'Master', 'salon': 'Salon',
           'period': 'Period', 'date': 'Date', 'service': 'Service', 'price': 'Price', 'base': 'Base', 'rate': 'Rate',
           'amount': 'Pay', 'revenue': 'Revenue', 'commission': 'For services', 'base_salary': 'Base salary',
           'adjustments': 'Adjustments', 'total': 'Total', 'paid': 'Paid', 'left': 'Left to pay', 'rule': 'Rule',
           'payment_missing': 'payment not entered', 'payment_review': 'payment to check', 'rule_currency': 'other currency',
           'payments': 'Payments', 'per_service': 'per service'},
    'ru': {'title': 'Расчётный лист', 'draft': 'Черновик', 'accrued': 'Начислено', 'master': 'Мастер', 'salon': 'Салон',
           'period': 'Период', 'date': 'Дата', 'service': 'Услуга', 'price': 'Цена', 'base': 'База', 'rate': 'Ставка',
           'amount': 'Начислено', 'revenue': 'Выручка', 'commission': 'За услуги', 'base_salary': 'Оклад',
           'adjustments': 'Корректировки', 'total': 'Итого', 'paid': 'Выплачено', 'left': 'К выплате', 'rule': 'Правило',
           'payment_missing': 'оплата не внесена', 'payment_review': 'проверить оплату', 'rule_currency': 'другая валюта',
           'payments': 'Выплаты', 'per_service': 'за услугу'},
    'cs': {'title': 'Výplatní list', 'draft': 'Koncept', 'accrued': 'Zaúčtováno', 'master': 'Mistr', 'salon': 'Salon',
           'period': 'Období', 'date': 'Datum', 'service': 'Služba', 'price': 'Cena', 'base': 'Základ', 'rate': 'Sazba',
           'amount': 'Mzda', 'revenue': 'Tržba', 'commission': 'Za služby', 'base_salary': 'Základní mzda',
           'adjustments': 'Úpravy', 'total': 'Celkem', 'paid': 'Vyplaceno', 'left': 'K výplatě', 'rule': 'Pravidlo',
           'payment_missing': 'platba nezadána', 'payment_review': 'zkontrolovat platbu', 'rule_currency': 'jiná měna',
           'payments': 'Výplaty', 'per_service': 'za službu'},
    'pl': {'title': 'Pasek wynagrodzenia', 'draft': 'Wersja robocza', 'accrued': 'Naliczono', 'master': 'Mistrz', 'salon': 'Salon',
           'period': 'Okres', 'date': 'Data', 'service': 'Usługa', 'price': 'Cena', 'base': 'Podstawa', 'rate': 'Stawka',
           'amount': 'Do wypłaty', 'revenue': 'Przychód', 'commission': 'Za usługi', 'base_salary': 'Pensja podstawowa',
           'adjustments': 'Korekty', 'total': 'Razem', 'paid': 'Wypłacono', 'left': 'Do wypłaty', 'rule': 'Zasada',
           'payment_missing': 'nie wprowadzono płatności', 'payment_review': 'płatność do sprawdzenia', 'rule_currency': 'inna waluta',
           'payments': 'Wypłaty', 'per_service': 'za usługę'},
    'de': {'title': 'Gehaltsabrechnung', 'draft': 'Entwurf', 'accrued': 'Verbucht', 'master': 'Meister', 'salon': 'Salon',
           'period': 'Zeitraum', 'date': 'Datum', 'service': 'Leistung', 'price': 'Preis', 'base': 'Basis', 'rate': 'Satz',
           'amount': 'Vergütung', 'revenue': 'Umsatz', 'commission': 'Für Leistungen', 'base_salary': 'Grundgehalt',
           'adjustments': 'Korrekturen', 'total': 'Gesamt', 'paid': 'Ausgezahlt', 'left': 'Auszuzahlen', 'rule': 'Regel',
           'payment_missing': 'Zahlung nicht eingetragen', 'payment_review': 'Zahlung prüfen', 'rule_currency': 'andere Währung',
           'payments': 'Auszahlungen', 'per_service': 'pro Leistung'},
}


def _money(value, currency):
    value = Decimal(str(value or 0)).quantize(Decimal('.01'))
    return f"{value:,.2f}".replace(',', ' ') + f" {currency or ''}".rstrip()


def render_salary_pdf(calc, *, master, salon, lines, adjustments, payments, locale='en', compress=True) -> bytes:
    text = LABELS.get(locale, LABELS['en'])
    currency = calc.currency
    pdf = FPDF(format='A4')
    pdf.set_compression(compress)
    pdf.set_margins(15, 15, 15)
    pdf.add_font('DejaVu', '', str(FONTS / 'DejaVuSans.ttf'))
    pdf.add_font('DejaVu', 'B', str(FONTS / 'DejaVuSans-Bold.ttf'))
    pdf.add_page()
    width = pdf.epw

    def row(label, value, bold=False):
        pdf.set_font('DejaVu', 'B' if bold else '', 10)
        pdf.cell(width * 0.6, 6, label)
        pdf.cell(width * 0.4, 6, value, align='R', new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.set_font('DejaVu', 'B', 16)
    pdf.cell(width, 9, f"{text['title']} — {text.get(calc.status, calc.status)}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font('DejaVu', '', 10)
    period = f"{calc.period_start:%d.%m.%Y} – {calc.period_end:%d.%m.%Y}"
    for label, value in ((text['salon'], salon), (text['master'], master), (text['period'], period)):
        pdf.cell(width, 5.5, f"{label}: {value or ''}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    if calc.rule_applied:
        pdf.cell(width, 5.5, f"{text['rule']}: {calc.rule_applied.get('rule_name', '')}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(3)

    columns = [(text['date'], 0.13, 'L'), (text['service'], 0.33, 'L'), (text['price'], 0.13, 'R'),
               (text['base'], 0.13, 'R'), (text['rate'], 0.13, 'R'), (text['amount'], 0.15, 'R')]
    pdf.set_font('DejaVu', 'B', 8.5)
    for label, share, align in columns:
        pdf.cell(width * share, 6, label, border='B', align=align)
    pdf.ln()
    for line in lines:
        rate = f"{Decimal(str(line.value)):g} %" if line.kind == 'percent' else f"{_money(line.value, currency)} {text['per_service']}"
        name = line.service_name or ''
        if line.marks:
            name += ' (' + ', '.join(text.get(mark, mark) for mark in line.marks) + ')'
        values = [f"{line.visit_date:%d.%m.%Y}", name, _money(line.price, ''), _money(line.base, ''), rate,
                  _money(line.amount, '')]
        pdf.set_font('DejaVu', '', 8.5)
        heights = []
        for (label, share, align), value in zip(columns, values):
            heights.append(len(pdf.multi_cell(width * share, 5, value, dry_run=True, output='LINES')))
        height = 5 * max(heights)
        if pdf.get_y() + height > pdf.page_break_trigger:
            pdf.add_page()
        top = pdf.get_y()
        x = pdf.l_margin
        for (label, share, align), value in zip(columns, values):
            pdf.set_xy(x, top)
            pdf.multi_cell(width * share, 5, value, align=align)
            x += width * share
        pdf.set_xy(pdf.l_margin, top + height)
    pdf.ln(4)

    row(text['revenue'], _money(calc.total_revenue_exact, currency))
    row(text['commission'], _money(calc.commission_amount_exact, currency))
    row(text['base_salary'], _money(calc.base_salary_exact, currency))
    for adjustment in adjustments:
        label = adjustment.description or adjustment.type
        row(f"{text['adjustments']}: {label}", _money(adjustment.amount_exact, currency))
    row(text['total'], _money(calc.total_with_adjustments_exact, currency), bold=True)
    for payment in payments:
        row(f"{text['payments']}: {payment.payment_date:%d.%m.%Y}", _money(payment.amount_exact, currency))
    paid = Decimal(str(calc.paid_amount_exact or 0))
    row(text['paid'], _money(paid, currency))
    row(text['left'], _money(Decimal(str(calc.total_with_adjustments_exact or 0)) - paid, currency), bold=True)
    return bytes(pdf.output())
