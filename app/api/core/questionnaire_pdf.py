"""A filled questionnaire as a PDF: the questions as the guest saw them, the answers and the
drawn signature. DejaVu covers Cyrillic and Czech; the frame labels follow the reader's language."""
import base64
import binascii
from datetime import datetime
from io import BytesIO
from typing import Any, Optional
from zoneinfo import ZoneInfo

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from app.api.core.payroll_pdf import FONTS
from app.api.core.questionnaire_answers import SIGNATURE_PREFIX

COMPRESS = True
BLANK = "—"

LABELS = {
    "en": {"salon": "Salon", "client": "Client", "visit": "Visit", "submitted": "Submitted", "version": "Version",
           "yes": "Yes", "no": "No"},
    "ru": {"salon": "Салон", "client": "Клиент", "visit": "Визит", "submitted": "Отправлено", "version": "Версия",
           "yes": "Да", "no": "Нет"},
    "cs": {"salon": "Salon", "client": "Klient", "visit": "Návštěva", "submitted": "Odesláno", "version": "Verze",
           "yes": "Ano", "no": "Ne"},
    "pl": {"salon": "Salon", "client": "Klient", "visit": "Wizyta", "submitted": "Wysłano", "version": "Wersja",
           "yes": "Tak", "no": "Nie"},
    "de": {"salon": "Salon", "client": "Kunde", "visit": "Termin", "submitted": "Gesendet", "version": "Version",
           "yes": "Ja", "no": "Nein"},
}


def _labels(locale: str) -> dict:
    return LABELS.get(locale, LABELS["en"])


def _option(field: dict, value: Any) -> str:
    for option in field.get("options") or []:
        if option.get("value") == value:
            return str(option.get("label") or value)
    return str(value)


def answer_rows(fields: list[dict], answers: dict[str, Any], locale: str) -> list[tuple[str, str, Optional[str]]]:
    """(question, answer as text, signature data URL or None) for every field of the version."""
    text = _labels(locale)
    rows = []
    for field in fields:
        key, kind, label = field.get("key"), field.get("type"), str(field.get("label") or field.get("key") or "")
        value = answers.get(key) if key else None
        if kind == "signature":
            drawn = value if isinstance(value, str) and value.startswith(SIGNATURE_PREFIX) else None
            rows.append((label, "" if drawn else BLANK, drawn))
            continue
        if value is None or value == "" or value == []:
            shown = BLANK
        elif kind == "boolean":
            shown = text["yes"] if value is True else text["no"] if value is False else BLANK
        elif kind == "single_choice":
            shown = _option(field, value)
        elif kind == "multi_choice" and isinstance(value, list):
            shown = ", ".join(_option(field, item) for item in value)
        else:
            shown = str(value)
        rows.append((label, shown, None))
    return rows


def _signature_image(data_url: str) -> Optional[BytesIO]:
    try:
        return BytesIO(base64.b64decode(data_url[len(SIGNATURE_PREFIX):], validate=True))
    except (binascii.Error, ValueError):
        return None


def _local(moment: Optional[datetime], timezone: Optional[str]) -> str:
    if moment is None:
        return ""
    try:
        zone = ZoneInfo(timezone or "UTC")
    except Exception:
        zone = ZoneInfo("UTC")
    aware = moment if moment.tzinfo else moment.replace(tzinfo=ZoneInfo("UTC"))
    return aware.astimezone(zone).strftime("%d.%m.%Y %H:%M")


def render_questionnaire_pdf(*, name: str, description: Optional[str], version: int, fields: list[dict],
                             answers: dict[str, Any], salon: str, client: str, visit_start: Optional[datetime],
                             submitted_at: Optional[datetime], timezone: Optional[str], locale: str = "en") -> bytes:
    text = _labels(locale)
    pdf = FPDF(format="A4")
    pdf.set_compression(COMPRESS)
    pdf.set_margins(15, 15, 15)
    pdf.set_auto_page_break(True, margin=15)
    pdf.add_font("DejaVu", "", str(FONTS / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
    pdf.add_page()
    width = pdf.epw

    pdf.set_font("DejaVu", "B", 16)
    pdf.multi_cell(width, 8, name, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    if description:
        pdf.set_font("DejaVu", "", 9.5)
        pdf.multi_cell(width, 5, description, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(2)
    pdf.set_font("DejaVu", "", 10)
    for label, value in ((text["salon"], salon), (text["client"], client),
                         (text["visit"], _local(visit_start, timezone)),
                         (text["submitted"], _local(submitted_at, timezone)),
                         (text["version"], str(version))):
        if value:
            pdf.cell(width, 5.5, f"{label}: {value}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(4)

    for label, shown, drawn in answer_rows(fields, answers, locale):
        pdf.set_font("DejaVu", "B", 10)
        pdf.multi_cell(width, 5.5, label, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        image = _signature_image(drawn) if drawn else None
        if image is not None:
            if pdf.get_y() + 30 > pdf.page_break_trigger:
                pdf.add_page()
            pdf.image(image, x=pdf.l_margin, y=pdf.get_y() + 1, w=80)
            pdf.set_y(pdf.get_y() + 30)
        else:
            pdf.set_font("DejaVu", "", 10)
            pdf.multi_cell(width, 5.5, shown or BLANK, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(2.5)
    return bytes(pdf.output())
