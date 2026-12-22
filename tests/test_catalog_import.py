"""R8a (22.12): import the salon's catalogues - services and products - from CSV or XLSX.

The same file first comes back as a preview (what each row would do and why a row cannot be taken), then with
apply=true the good rows are written. A row is matched by its name within the salon, so importing the same file
again changes nothing and never makes duplicates.
"""
import pytest

from app.db.models.product import Product
from app.db.models.service import Service
from app.db.models.user import User
from tests.tenant_world import build_tenant

URL = "/businesses/me/imports/catalog"


@pytest.fixture
def world(client, make_user, headers_for, db):
    a = build_tenant(client, make_user, headers_for, "Cata", "+420741")
    b = build_tenant(client, make_user, headers_for, "Catb", "+420742")
    a["emp_headers"] = headers_for(db.get(User, a["employee_user_id"]))
    return a, b


def _send(client, headers, kind, text, apply=False, name="list.csv"):
    return client.post(f"{URL}/{kind}", params={"apply": str(apply).lower()}, headers=headers,
                       files={"file": (name, text.encode("utf-8"), "text/csv")})


def _services(db, business_id):
    return {s.name: s for s in db.query(Service).filter(Service.business_id == business_id,
                                                         Service.deleted_at.is_(None)).all()}


SERVICES = "Name;Price;Duration;Category\nLadies cut;500;45;hair\nFull colour;1200,50;90;hair\n"


def test_preview_says_what_would_happen_and_writes_nothing(client, db, world):
    a, _ = world
    before = set(_services(db, a["business"]["id"]))
    r = _send(client, a["headers"], "services", SERVICES)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["applied"] is False
    assert body["columns"] == {"name": "Name", "price": "Price", "duration_minutes": "Duration", "category": "Category"}
    assert [(row["row_number"], row["key"], row["action"], row["errors"]) for row in body["rows"]] == [
        (2, "Ladies cut", "create", []), (3, "Full colour", "create", [])]
    assert body["counts"] == {"create": 2, "update": 0, "unchanged": 0, "error": 0}
    assert set(_services(db, a["business"]["id"])) == before


def test_apply_writes_and_the_same_file_again_changes_nothing(client, db, world):
    a, _ = world
    r = _send(client, a["headers"], "services", SERVICES, apply=True)
    assert r.status_code == 200, r.text
    assert r.json()["applied"] is True and r.json()["counts"]["create"] == 2
    services = _services(db, a["business"]["id"])
    cut = services["Ladies cut"]
    assert float(cut.price) == 500 and cut.duration_minutes == 45 and cut.category == "hair" and cut.is_active
    assert float(services["Full colour"].price) == 1200.5
    # the master who imports can be booked for it, as with a service made by hand
    listed = client.get("/services/", params={"per_page": 100}, headers=a["headers"]).json()["items"]
    assert {"Ladies cut", "Full colour"} <= {s["name"] for s in listed}

    again = _send(client, a["headers"], "services", SERVICES.replace("Ladies cut", "LADIES CUT "), apply=True).json()
    assert again["counts"] == {"create": 0, "update": 0, "unchanged": 2, "error": 0}
    assert len(_services(db, a["business"]["id"])) == len(services)

    changed = _send(client, a["headers"], "services", "Name;Price\nFull colour;1300\n", apply=True).json()
    assert [(row["key"], row["action"]) for row in changed["rows"]] == [("Full colour", "update")]
    db.expire_all()
    colour = _services(db, a["business"]["id"])["Full colour"]
    assert float(colour.price) == 1300 and colour.duration_minutes == 90   # an absent column leaves the value


def test_bad_rows_are_reported_and_only_good_rows_are_written(client, db, world):
    a, _ = world
    text = "Name;Price;Duration\n;100;30\nPedicure;abc;30\nManicure;300;-5\nMassage;800;60\nMassage;900;60\n"
    body = _send(client, a["headers"], "services", text, apply=True).json()
    errors = {row["row_number"]: row["errors"] for row in body["rows"] if row["errors"]}
    assert errors == {2: ["name_required"], 3: ["price_invalid"], 4: ["duration_invalid"], 6: ["duplicate_in_file"]}
    assert body["counts"] == {"create": 1, "update": 0, "unchanged": 0, "error": 4}
    names = set(_services(db, a["business"]["id"]))
    assert "Massage" in names and not {"Pedicure", "Manicure"} & names


def test_headers_in_other_languages(client, world):
    a, _ = world
    cs = _send(client, a["headers"], "services", "Název;Cena;Délka (min)\nStřih;450;30\n").json()
    ru = _send(client, a["headers"], "services", "Название;Цена;Длительность\nСтрижка;450;30\n").json()
    assert cs["columns"] == {"name": "Název", "price": "Cena", "duration_minutes": "Délka (min)"}
    assert ru["columns"] == {"name": "Название", "price": "Цена", "duration_minutes": "Длительность"}
    assert cs["counts"]["create"] == ru["counts"]["create"] == 1


def test_a_file_without_a_name_column_is_refused(client, world):
    a, _ = world
    r = _send(client, a["headers"], "services", "Price;Duration\n100;30\n")
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "catalog_import_name_column"


PRODUCTS = "Name;Unit;Price;Quantity;Minimum;Barcode\nShampoo 1l;pcs;12.5;10;2;8590001\nDye 7.1;ml;0.4;500;100;\n"


def test_products_take_the_salon_currency_and_keep_their_stock_on_reimport(client, db, world):
    a, _ = world
    body = _send(client, a["headers"], "products", PRODUCTS, apply=True).json()
    assert body["counts"]["create"] == 2, body
    shampoo = db.query(Product).filter(Product.business_id == a["business"]["id"], Product.name == "Shampoo 1l").one()
    assert shampoo.unit == "pcs" and float(shampoo.price_per_unit) == 12.5 and shampoo.quantity == 10
    assert shampoo.min_quantity == 2 and shampoo.barcode == "8590001"
    assert shampoo.currency == (a["business"].get("currency") or "EUR")
    # stock moves by receipts and sales, not by a price list: a new quantity is not taken over
    again = _send(client, a["headers"], "products", PRODUCTS.replace(";10;2;", ";99;2;"), apply=True).json()
    assert again["counts"] == {"create": 0, "update": 0, "unchanged": 2, "error": 0}
    db.expire_all()
    assert db.get(Product, shampoo.id).quantity == 10
    priced = _send(client, a["headers"], "products", "Name;Price\nShampoo 1l;13\n", apply=True).json()
    assert priced["rows"][0]["action"] == "update"
    db.expire_all()
    assert float(db.get(Product, shampoo.id).price_per_unit) == 13


def test_salons_never_mix_and_staff_cannot_import(client, db, world):
    a, b = world
    assert _send(client, b["headers"], "services", SERVICES, apply=True).json()["counts"]["create"] == 2
    # salon B's services do not make A's rows updates
    assert _send(client, a["headers"], "services", SERVICES).json()["counts"]["create"] == 2
    assert _send(client, a["emp_headers"], "services", SERVICES).status_code == 403
    assert _send(client, a["headers"], "unicorns", SERVICES).status_code == 404
