"""R8b (22.12): import the salon's staff and the clients' loyalty balances.

Staff go through the same hiring as the form and match by e-mail or phone: someone already in the salon is left as
is, someone else's account is never attached by a file. Balances match the client by phone or e-mail within the salon
and bring points and cashback (per currency) to the file's values with one "import" loyalty record - so the same
file again changes nothing.
"""
from decimal import Decimal

import pytest

from app.api.core import cashback_wallets
from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.employee import Employee
from app.db.models.loyalty_program import LoyaltyTransaction
from app.db.models.user import User
from tests.tenant_world import build_tenant

URL = "/businesses/me/imports/catalog"


@pytest.fixture
def world(client, make_user, headers_for, db):
    a = build_tenant(client, make_user, headers_for, "Peoa", "+420751")
    b = build_tenant(client, make_user, headers_for, "Peob", "+420752")
    a["emp_headers"] = headers_for(db.get(User, a["employee_user_id"]))
    return a, b


def _send(client, headers, kind, text, apply=False):
    return client.post(f"{URL}/{kind}", params={"apply": str(apply).lower()}, headers=headers,
                       files={"file": ("list.csv", text.encode("utf-8"), "text/csv")})


def _staff(db, business_id):
    return {e.employee_user.email for e in db.query(Employee).filter(Employee.business_id == business_id).all()}


def test_staff_are_hired_once(client, db, world):
    a, _ = world
    text = ("Name;E-mail;Phone;Position;Commission\n"
            "Iva Nova;iva.nova@example.com;+420777100200;Stylist;40\n"
            "Petr Maly;;+420777100300;Barber;\n"
            "Peoa Employee;peoa.emp@example.com;;;\n")
    preview = _send(client, a["headers"], "employees", text).json()
    assert [(r["key"], r["action"]) for r in preview["rows"]] == [
        ("Iva Nova", "create"), ("Petr Maly", "create"), ("Peoa Employee", "unchanged")]
    assert "iva.nova@example.com" not in _staff(db, a["business"]["id"])
    body = _send(client, a["headers"], "employees", text, apply=True).json()
    assert body["counts"] == {"create": 2, "update": 0, "unchanged": 1, "error": 0}, body
    iva = db.query(Employee).join(User, User.id == Employee.employee_user_id).filter(
        User.email == "iva.nova@example.com").one()
    assert iva.business_id == a["business"]["id"] and iva.position == "Stylist" and float(iva.commission_percentage) == 40
    again = _send(client, a["headers"], "employees", text, apply=True).json()
    assert again["counts"] == {"create": 0, "update": 0, "unchanged": 3, "error": 0}


def test_someone_elses_account_is_never_attached(client, world):
    a, b = world
    text = "Name;E-mail\nPeob Employee;peob.emp@example.com\nNo Contact;\nBad Mail;not-an-email\n"
    rows = _send(client, a["headers"], "employees", text, apply=True).json()["rows"]
    assert [(r["row_number"], r["errors"]) for r in rows] == [
        (2, ["user_exists"]), (3, ["email_or_phone_required"]), (4, ["email_invalid"])]


def test_only_owners_import_staff(client, world):
    a, _ = world
    assert _send(client, a["emp_headers"], "employees", "Name;E-mail\nX;x@example.com\n").status_code == 403


def test_balances_are_set_to_the_files_values_once(client, db, world):
    a, _ = world
    business_id, client_id = a["business"]["id"], a["client"]["id"]
    text = "Client;Phone;Points;Cashback;Currency\nPeoa Klientka;+420 751 200;120;35,50;EUR\n"
    preview = _send(client, a["headers"], "balances", text).json()
    assert [(r["key"], r["action"], r["errors"]) for r in preview["rows"]] == [("Peoa Klientka", "update", [])]
    body = _send(client, a["headers"], "balances", text, apply=True).json()
    assert body["counts"]["update"] == 1, body
    db.expire_all()
    relation = db.query(ClientBusinessRelation).filter_by(client_id=client_id, business_id=business_id).one()
    assert relation.loyalty_points == 120
    assert cashback_wallets.known_balance(db, client_id, business_id, "EUR") == Decimal("35.50")
    record = db.query(LoyaltyTransaction).filter_by(client_id=client_id, transaction_type="import").one()
    assert record.cashback_currency == "EUR" and record.cashback_amount_exact == Decimal("35.50")
    again = _send(client, a["headers"], "balances", text, apply=True).json()
    assert again["counts"] == {"create": 0, "update": 0, "unchanged": 1, "error": 0}
    lower = _send(client, a["headers"], "balances", "E-mail;Points\npeoa.client@example.com;100\n", apply=True).json()
    assert lower["rows"][0]["action"] == "update"
    db.expire_all()
    assert db.query(ClientBusinessRelation).filter_by(client_id=client_id, business_id=business_id).one().loyalty_points == 100
    assert cashback_wallets.known_balance(db, client_id, business_id, "EUR") == Decimal("35.50")


def test_balances_only_for_the_salons_own_clients(client, world):
    a, b = world
    text = "Phone;E-mail;Points\n+420752200;;10\n;nobody@example.com;10\n;;10\n+420751200;;abc\n"
    rows = _send(client, a["headers"], "balances", text, apply=True).json()["rows"]
    assert [r["errors"] for r in rows] == [["client_not_found"], ["client_not_found"], ["email_or_phone_required"],
                                           ["points_invalid"]]


def test_a_people_file_needs_a_contact_column(client, world):
    a, _ = world
    r = _send(client, a["headers"], "balances", "Client;Points\nAnna;10\n")
    assert r.status_code == 422 and r.json()["error"]["detail"]["code"] == "catalog_import_contact_column"
