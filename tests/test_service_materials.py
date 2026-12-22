"""R6: a service lists the products it uses up, with quantities. Completing a visit writes them off once, taking the
visit back from completed returns them. Their cost shows in the profit report next to the profit (the purchases are
already expenses, so it is not taken off twice), and payroll counts the materials once."""
from datetime import timedelta
from decimal import Decimal

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from app.db.models.product import Product
from app.db.models.product_usage import ProductUsage
from tests.test_multi_service import _ok
from tests.test_payroll_materials import _business_id, _calculate, _employee, _materials, _mode

pytest_plugins = ["tests.test_multi_service"]


def _product(client, salon, price=10, quantity=100, name="Dye"):
    return _ok(client.post("/products/", headers=salon["headers"], json={
        "business_id": _business_id(client, salon), "name": name, "quantity": quantity,
        "price_per_unit": price}), "product")


def _norms(client, salon, service_id, rows):
    return client.put(f"/services/{service_id}/materials", headers=salon["headers"], json={"materials": rows})


def _visit(client, salon, specialist_id, status="planned", hours=0):
    body = {"client_id": salon["client"]["id"], "specialist_id": specialist_id, "service_id": salon["first"]["id"],
            "price": 100, "date_start": (salon["start"] + timedelta(hours=hours)).isoformat(), "status": status}
    if status == "completed":
        body["payment_method"] = "cash"
    return _ok(client.post("/visits/", headers=salon["headers"], json=body), "visit")


def _stock(db, product):
    db.expire_all()
    return db.get(Product, product["id"]).quantity


def _norm_rows(db, visit):
    db.expire_all()
    return db.query(ProductUsage).filter(ProductUsage.visit_id == visit["id"], ProductUsage.source == "norm").all()


def test_a_service_keeps_its_material_norms(client, salon, make_user, headers_for):
    dye = _product(client, salon)
    saved = _norms(client, salon, salon["first"]["id"], [{"product_id": dye["id"], "quantity": "2.5"}])
    assert saved.status_code == 200, saved.text
    rows = _ok(client.get(f"/services/{salon['first']['id']}/materials", headers=salon["headers"]), "norms")
    assert [(row["product_id"], Decimal(row["quantity"])) for row in rows] == [(dye["id"], Decimal("2.5"))]
    assert _norms(client, salon, salon["first"]["id"], [{"product_id": dye["id"], "quantity": "0"}]).status_code == 422
    other = make_user("business_owner", full_name="Norm Other", email="norm.other@example.com")
    other_headers = headers_for(other)
    client.post("/businesses/", json={"name": "Norm Other Salon", "business_type": "salon"}, headers=other_headers)
    foreign = client.put(f"/services/{salon['first']['id']}/materials", headers=other_headers,
                         json={"materials": []})
    assert foreign.status_code in (403, 404)


def test_completing_writes_off_once_and_undoing_returns(client, db, salon):
    dye = _product(client, salon)
    _norms(client, salon, salon["first"]["id"], [{"product_id": dye["id"], "quantity": "2"}])
    visit = _visit(client, salon, salon["owner"].id)
    assert _stock(db, dye) == 100 and _norm_rows(db, visit) == []
    _ok(client.put(f"/visits/{visit['id']}", headers=salon["headers"],
                   json={"status": "completed", "payment_method": "cash"}), "complete")
    assert _stock(db, dye) == 98 and len(_norm_rows(db, visit)) == 1
    _ok(client.put(f"/visits/{visit['id']}", headers=salon["headers"], json={"note": "again"}), "edit")
    assert _stock(db, dye) == 98 and len(_norm_rows(db, visit)) == 1
    _ok(client.put(f"/visits/{visit['id']}", headers=salon["headers"], json={"status": "planned"}), "undo")
    assert _stock(db, dye) == 100 and _norm_rows(db, visit) == []


def test_a_visit_entered_as_completed_writes_off_too(client, db, salon):
    dye = _product(client, salon)
    _norms(client, salon, salon["first"]["id"], [{"product_id": dye["id"], "quantity": "3"}])
    visit = _visit(client, salon, salon["owner"].id, status="completed")
    assert _stock(db, dye) == 97 and len(_norm_rows(db, visit)) == 1


def test_the_cost_shows_in_the_profit_report_and_payroll_counts_it_once(client, db, salon):
    dye = _product(client, salon, price=10)
    _norms(client, salon, salon["first"]["id"], [{"product_id": dye["id"], "quantity": "2"}])
    employee = _employee(client, salon, "7")
    _visit(client, salon, employee["employee_user_id"], status="completed")
    window = {"date_from": (salon["start"] - timedelta(days=1)).isoformat(),
              "date_to": (salon["start"] + timedelta(days=1)).isoformat()}
    report = _ok(client.get("/expenses/reports/profit", headers=salon["headers"], params=window), "profit")
    assert [(row["currency"], Decimal(str(row["amount"]))) for row in report["materials_cost"]] == [
        (dye["currency"], Decimal("20.00"))]
    _mode(client, salon, "full")
    salary = _calculate(client, salon, employee["id"])
    assert [Decimal(str(row["amount"])) for row in _materials(client, salon, employee["id"], salary)] == [Decimal("-20")]


def test_material_norms_roll_back_and_forth(db):
    config = Config("alembic.ini")
    db.rollback()
    try:
        command.downgrade(config, "0150_cancel_window")
        assert "service_materials" not in inspect(db.get_bind()).get_table_names()
    finally:
        command.upgrade(config, "head")
    assert "service_materials" in inspect(db.get_bind()).get_table_names()
