"""Import from Altegio (D7): their client export goes through the wizard without hand fixes.

The file is synthetic, built from Altegio's import format (knowledge base, "Importing clients
from Excel"): Name, Phone, Additional phone, Email, Comment, Date of birth, Gender, Total spent,
Total paid, Discount, Card. Phones are digits with the country code and no plus, often stored
by Excel as numbers; gender is M/F or 1/2; the birthday is DD-MM-YYYY or just DD-MM.
"""
import io
from datetime import timedelta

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
                       "birth_date": "Date of birth", "gender": "Gender", "client_note": "Comment"}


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


# Appointments, from the items of Altegio's "Appointments" import (knowledge base): date as
# 04.01.2022 10:30, staff by ID and name, several services joined by ##, status as -1/0/1/2 or text.
VISIT_HEADERS = ["Date", "Team member ID", "Client phone number", "Client name", "Team member name", "Duration",
                 "Service ID", "Service name", "Service price", "Discount on service", "Comment",
                 "Appointment status", "Cash register ID", "Paid amount"]
VISIT_ROWS = [
    ["04.01.2026 10:30", 11, 420777100301, "Eva Malá", "Alpha Owner", 3600, 5, "Manikúra", 800, 0, None, 1, 1, 800],
    ["05.01.2026 09:00", 11, 420777100302, "Iva Velká", "Alpha Owner", 5400, "5##6", "Manikúra##Lakování",
     "800##300", 0, None, -1, None, None],
    ["06.01.2026 12:15", 11, 420777100303, "Ola Nová", "Alpha Owner", 3600, 5, "Manikúra", 800, 0,
     "Alergie na latex", "Confirmed", None, None],
    ["07.01.2026 12:15", 11, 420777100304, "Lea Stará", "Alpha Owner", 3600, 5, "Manikúra", 800, 0, None, 0,
     None, None],
]


def test_altegio_appointments_come_in_as_visits(client, db, make_user, headers_for):
    from app.db.models.visit import Visit

    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070073")
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(VISIT_HEADERS)
    for row in VISIT_ROWS:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    body = _upload(client, world["headers"], buffer.getvalue()).json()
    mapping = body["suggested_mapping"]
    assert mapping == {"full_name": "Client name", "phone": "Client phone number", "visit_date": "Date",
                       "visit_service": "Service name", "visit_specialist": "Team member name",
                       "visit_price": "Service price", "visit_status": "Appointment status",
                       "visit_duration": "Duration", "visit_note": "Comment"}
    assert client.put(f"/businesses/me/imports/{body['id']}/mapping", json={"mapping": mapping},
                      headers=world["headers"]).status_code == 200
    batch = client.post(f"/businesses/me/imports/{body['id']}/preview", json={"duplicate_policy": "skip"},
                        headers=world["headers"]).json()
    rows = client.get(f"/businesses/me/imports/{body['id']}/rows", headers=world["headers"]).json()
    assert batch["error_count"] == 0, rows
    assert _confirm(client, world["headers"], batch).status_code == 200

    db.expire_all()
    visits = {v.client.full_name: v for v in db.query(Visit).filter(Visit.business_id == world["business"]["id"])
              if v.client and v.client.full_name in {r[3] for r in VISIT_ROWS}}
    assert visits["Eva Malá"].status == "completed" and float(visits["Eva Malá"].price) == 800
    # Altegio gives the duration in seconds
    assert visits["Eva Malá"].date_end - visits["Eva Malá"].date_start == timedelta(minutes=60)
    # several services: named like a visit made by hand, the price is the whole visit
    assert visits["Iva Velká"].service_name == "Manikúra + Lakování" and float(visits["Iva Velká"].price) == 1100
    assert visits["Iva Velká"].status == "no_show"
    assert visits["Ola Nová"].status == "planned"
    # W36: the appointment comment is the visit's note
    assert visits["Ola Nová"].note == "Alergie na latex" and visits["Eva Malá"].note is None
    assert visits["Lea Stará"].status == "planned"


def _import_visits(client, world, rows, headers=VISIT_HEADERS):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    body = _upload(client, world["headers"], buffer.getvalue()).json()
    assert client.put(f"/businesses/me/imports/{body['id']}/mapping", json={"mapping": body["suggested_mapping"]},
                      headers=world["headers"]).status_code == 200
    batch = client.post(f"/businesses/me/imports/{body['id']}/preview", json={"duplicate_policy": "skip"},
                        headers=world["headers"]).json()
    rows_out = client.get(f"/businesses/me/imports/{body['id']}/rows", headers=world["headers"]).json()["items"]
    return batch, rows_out


def _visit_of(db, world, client_name):
    from app.db.models.visit import Visit

    db.expire_all()
    return next(v for v in db.query(Visit).filter(Visit.business_id == world["business"]["id"])
                if v.client and v.client.full_name == client_name)


def test_several_altegio_services_become_one_item_each(client, db, make_user, headers_for):
    """W35: "Manikúra##Lakování" is one visit with two services, each with its own price and new service."""
    from app.db.models.service import Service

    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070074")
    batch, rows = _import_visits(client, world, VISIT_ROWS[:2])
    assert batch["error_count"] == 0, rows
    assert _confirm(client, world["headers"], batch).status_code == 200

    visit = _visit_of(db, world, "Iva Velká")
    items = sorted(visit.items, key=lambda item: item.position)
    assert [(i.service_name, float(i.price)) for i in items] == [("Manikúra", 800), ("Lakování", 300)]
    assert float(visit.price) == 1100 and visit.service_name == "Manikúra + Lakování"
    # one duration for the visit (90 min) shared by two services with no catalogue duration: half each
    assert [i.duration_minutes for i in items] == [45, 45]
    assert items[0].date_start == visit.date_start and items[0].date_end == items[1].date_start
    assert items[1].date_end == visit.date_end == visit.date_start + timedelta(minutes=90)
    assert all(i.specialist_id == visit.specialist_id for i in items)
    # "Manikúra" came in with Eva's row and is taken again; "Lakování" is new
    names = [s.name for s in db.query(Service).filter(Service.business_id == world["business"]["id"],
                                                      Service.name.in_(["Manikúra", "Lakování"]))]
    assert sorted(names) == ["Lakování", "Manikúra"]
    assert items[0].service_id == _visit_of(db, world, "Eva Malá").service_id

    shown = client.get(f"/visits/{visit.id}", headers=world["headers"])
    assert shown.status_code == 200, shown.text
    assert [i["service_name"] for i in shown.json()["items"]] == ["Manikúra", "Lakování"]


def test_durations_per_service_and_a_catalogue_split(client, db, make_user, headers_for):
    """Durations joined by ## go to their services; one total is split by the catalogue durations."""
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070075")
    assert client.post("/services/", json={"name": "Střih", "duration_minutes": 60, "price": 500,
                                                 "specialist_id": world["owner"].id},
                       headers=world["headers"]).status_code in (200, 201)
    assert client.post("/services/", json={"name": "Foukaná", "duration_minutes": 30, "price": 250,
                                                 "specialist_id": world["owner"].id},
                       headers=world["headers"]).status_code in (200, 201)
    rows = [
        ["08.01.2026 10:00", 11, 420777100311, "Per Part", "Alpha Owner", "2700##900", None, "Střih##Foukaná",
         "500##250", 0, None, 1, None, None],
        ["09.01.2026 10:00", 11, 420777100312, "By Catalogue", "Alpha Owner", 7200, None, "Střih##Foukaná",
         "900", 0, None, 1, None, None],
        ["10.01.2026 10:00", 11, 420777100313, "No Price", "Alpha Owner", None, None, "Střih##Foukaná",
         None, 0, None, 1, None, None],
    ]
    batch, out = _import_visits(client, world, rows)
    assert batch["error_count"] == 0, out
    assert _confirm(client, world["headers"], batch).status_code == 200

    per_part = sorted(_visit_of(db, world, "Per Part").items, key=lambda i: i.position)
    assert [i.duration_minutes for i in per_part] == [45, 15]
    # 120 min split 2:1 like the catalogue; one price for two services stays the visit total only
    by_catalogue = _visit_of(db, world, "By Catalogue")
    items = sorted(by_catalogue.items, key=lambda i: i.position)
    assert [i.duration_minutes for i in items] == [80, 40]
    assert float(by_catalogue.price) == 900 and [i.price for i in items] == [None, None]
    # nothing in the file: the catalogue durations and prices
    no_price = _visit_of(db, world, "No Price")
    items = sorted(no_price.items, key=lambda i: i.position)
    assert [i.duration_minutes for i in items] == [60, 30]
    assert [float(i.price) for i in items] == [500, 250] and float(no_price.price) == 750
    assert no_price.date_end - no_price.date_start == timedelta(minutes=90)


def test_duration_formats_and_bad_durations(client, db, make_user, headers_for):
    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070076")
    headers = ["Client name", "Client phone number", "Date", "Service name", "Duration"]
    rows = [
        ["Minutes", 420777100321, "11.01.2026 10:00", "Pedikúra", 45],
        ["Hours", 420777100322, "11.01.2026 12:00", "Pedikúra", "1:30"],
        ["Seconds", 420777100323, "11.01.2026 14:00", "Pedikúra", 1800],
        ["Junk", 420777100324, "11.01.2026 16:00", "Pedikúra", "soon"],
        ["Too Long", 420777100325, "12.01.2026 10:00", "Pedikúra", "25:00"],
    ]
    batch, out = _import_visits(client, world, rows, headers=headers)
    errors = {row["row_number"]: row["error_code"] for row in out if row["status"] == "error"}
    assert errors == {5: "invalid_duration", 6: "invalid_duration"}, out
    assert batch["error_count"] == 2
    assert _confirm(client, world["headers"], batch).status_code == 200
    for name, minutes in (("Minutes", 45), ("Hours", 90), ("Seconds", 30)):
        visit = _visit_of(db, world, name)
        assert visit.date_end - visit.date_start == timedelta(minutes=minutes), name


def test_the_client_comment_becomes_one_note_on_the_card(client, db, make_user, headers_for):
    """W36: Altegio's client "Comment" is a note on the card, written by whoever imports; a second import adds no copy."""
    from app.db.models.client_note import ClientNote

    world = build_tenant(client, make_user, headers_for, "Alpha", "+42070077")

    def run(policy, rows):
        body = _upload(client, world["headers"], _altegio_xlsx(rows)).json()
        assert client.put(f"/businesses/me/imports/{body['id']}/mapping", json={"mapping": body["suggested_mapping"]},
                          headers=world["headers"]).status_code == 200
        batch = client.post(f"/businesses/me/imports/{body['id']}/preview", json={"duplicate_policy": policy},
                            headers=world["headers"]).json()
        assert batch["error_count"] == 0
        assert _confirm(client, world["headers"], batch).status_code == 200

    run("skip", ALTEGIO_ROWS)
    # the same export a week later (one more client; the same file twice is refused at upload)
    run("update", [*ALTEGIO_ROWS, ["Nová Klientka", 420777100206, None, None, None, None, "F", 0, 0, None, None]])
    db.expire_all()
    jana = db.query(Client).filter(Client.full_name == "Jana Nováková").one()
    notes = db.query(ClientNote).filter(ClientNote.client_id == jana.id).all()
    assert [(n.body, n.author_id, n.business_id) for n in notes] == [("VIP", world["owner"].id, world["business"]["id"])]
    petr = db.query(Client).filter(Client.full_name == "Petr Svoboda").one()
    assert db.query(ClientNote).filter(ClientNote.client_id == petr.id).count() == 0
    shown = client.get(f"/clients/{jana.id}/notes", headers=world["headers"])
    assert shown.status_code == 200, shown.text
    assert "VIP" in shown.text
