"""Import from Altegio (D7): their client export goes through the wizard without hand fixes.

The file is synthetic, built from Altegio's import format (knowledge base, "Importing clients
from Excel"): Name, Phone, Additional phone, Email, Comment, Date of birth, Gender, Total spent,
Total paid, Discount, Card. Phones are digits with the country code and no plus, often stored
by Excel as numbers; gender is M/F or 1/2; the birthday is DD-MM-YYYY or just DD-MM.
"""
import io

from openpyxl import Workbook

from app.db.models.client import Client
from tests.tenant_world import build_tenant
from tests.test_imports import _confirm

ALTEGIO_HEADERS = ["Name", "Phone", "Additional phone", "Email", "Comment", "Date of birth", "Gender",
                   "Total spent", "Total paid", "Discount", "Card"]
ALTEGIO_ROWS = [
    ["Jana Nováková", 420777100201, None, "jana@example.com", "VIP", "15-03-1990", "F", 12500, 12500, 5, "A-1"],
    ["Petr Svoboda", "420777100202", "420602100202", None, None, "01-12", "M", 0, 0, None, None],
    ["Olga Ivanova", "00420777100203", None, None, None, None, 2, 900.5, 900.5, None, None],
    ["Tomáš Dvořák", "+420 777 100 204", None, None, None, "28-02-1985", 1, None, None, None, None],
    ["Unknown Gender", 420777100205, None, None, None, None, 0, None, None, None, None],
]


def _altegio_xlsx(rows=ALTEGIO_ROWS):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(ALTEGIO_HEADERS)
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _upload(client, headers, content):
    return client.post(
        "/businesses/me/imports", headers=headers,
        files={"file": ("clients_export.xlsx", content,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})


def test_the_altegio_columns_are_recognised(client, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070071")
    uploaded = _upload(client, world["headers"], _altegio_xlsx())
    assert uploaded.status_code == 200, uploaded.text
    mapping = uploaded.json()["suggested_mapping"]
    assert mapping == {"full_name": "Name", "phone": "Phone", "phone2": "Additional phone", "email": "Email",
                       "birth_date": "Date of birth", "gender": "Gender"}


def test_an_altegio_client_export_imports_without_row_errors(client, db, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070072")
    body = _upload(client, world["headers"], _altegio_xlsx()).json()
    assert client.put(f"/businesses/me/imports/{body['id']}/mapping", json={"mapping": body["suggested_mapping"]},
                      headers=world["headers"]).status_code == 200
    previewed = client.post(f"/businesses/me/imports/{body['id']}/preview", json={"duplicate_policy": "skip"},
                            headers=world["headers"])
    assert previewed.status_code == 200, previewed.text
    batch = previewed.json()
    rows = client.get(f"/businesses/me/imports/{body['id']}/rows", headers=world["headers"]).json()
    assert batch["error_count"] == 0, rows
    confirmed = _confirm(client, world["headers"], batch)
    assert confirmed.status_code == 200, confirmed.text

    db.expire_all()
    by_name = {c.full_name: c for c in db.query(Client).filter(Client.full_name.in_([r[0] for r in ALTEGIO_ROWS]))}
    assert len(by_name) == 5
    jana = by_name["Jana Nováková"]
    assert jana.contact_phone == "+420777100201"
    assert jana.contact_email == "jana@example.com"
    assert jana.birth_date.isoformat() == "1990-03-15" and jana.gender == "female"
    petr = by_name["Petr Svoboda"]
    assert petr.contact_phone == "+420777100202" and petr.gender == "male"
    assert "+420602100202" in {c.value for c in petr.contacts if c.kind == "phone"}
    # a birthday without the year cannot be a date; the client still comes in
    assert petr.birth_date is None
    assert by_name["Olga Ivanova"].contact_phone == "+420777100203"
    assert by_name["Olga Ivanova"].gender == "female"
    assert by_name["Tomáš Dvořák"].gender == "male"
    assert by_name["Unknown Gender"].gender is None
